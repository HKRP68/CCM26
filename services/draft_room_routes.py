"""The Draft Room page and API, served by both the main site and the website.

Telegram signs a Mini App launch with the token of the bot that opened it.
The dedicated franchise bot is a different bot, so a launch signed by either
configured token is accepted. Bearer identities and roles are never read from
the request; every action goes through the shared draft services.
"""
import gzip
import io
import logging
import os
import threading
from datetime import datetime
from functools import lru_cache

from flask import Response, render_template, request
from sqlalchemy.exc import IntegrityError, OperationalError

from services import auction_service as A, auction_webapp as W

logger = logging.getLogger(__name__)

# The Draft Room plays the draft. Administration stays on the website, where
# every change has its own preview and reason.
ACTIONS = frozenset({'draft_pick', 'draft_pick_answer', 'draft_skip', 'draft_skip_answer',
                     'draft_done', 'draft_done_answer', 'draft_return',
                     'draft_preseason_preview', 'draft_preseason_answer', 'draft_preseason_offer',
                     'draft_preseason_plan', 'draft_preseason_plan_answer', 'draft_preseason_trade_answer'})


def launch_user_id(init_data):
    """The verified Telegram user of a launch by the main or franchise bot."""
    from services.webapp_auth import get_user_id, verify_init_data
    for name in ('BOT_TOKEN', 'FRANCHISE_BOT_TOKEN'):
        token = os.getenv(name, '').strip()
        verified = verify_init_data(init_data, token) if token else None
        if verified:
            return get_user_id(verified)
    return None


@lru_cache(maxsize=512)
def _face(player_id, _path):
    from database import get_session
    from models import Player
    from services.player_portrait_service import get_player_portrait
    db = get_session()
    try:
        player = db.get(Player, player_id)
        portrait = get_player_portrait(player, include_global=False) if player is not None else None
    finally:
        db.close()
    if portrait is None:
        return None
    portrait.thumbnail((220, 260))
    buffer = io.BytesIO()
    portrait.save(buffer, format='WEBP', quality=82)
    return buffer.getvalue()


def register(app, csrf_exempt, member_rpc, *, browser_identity=None, dev_identity=None):
    """``browser_identity`` is the website's signed-in session (with its CSRF
    check); ``dev_identity`` is the main site's test-mode identity."""
    faces = threading.BoundedSemaphore(2)

    def member(chat_id, tg_id):
        try:
            row = ((member_rpc('getChatMember', params={'chat_id': chat_id, 'user_id': tg_id}, timeout=4) or {})
                   .get('result') or {})
        except Exception:
            logger.warning('Draft Room membership check unavailable', exc_info=True)
            return False
        return (row.get('status') in ('creator', 'administrator', 'member')
                or (row.get('status') == 'restricted' and row.get('is_member') is True))

    def identify():
        raw = request.headers.get('Authorization', '').removeprefix('tma ')
        if raw:
            return launch_user_id(raw) or (dev_identity(raw) if dev_identity else None)
        return browser_identity() if browser_identity else None

    def blocked(db, tg_id):
        from models import User
        from services import maintenance_service as maintenance
        from services.ban_guard import banned_error
        from services.config_service import get_config
        error = banned_error(db.query(User).filter(User.telegram_id == tg_id).first())
        if error:
            return error
        cfg = get_config(db)
        if maintenance.should_block_miniapp_path('/api/webapp/auction', tg_id, cfg):
            return dict(ok=False, error='maintenance', message=maintenance.get_maintenance_message(cfg)), 503
        return None

    def read(db, tg_id, data):
        from services import draft_room as room, franchise_draft as D
        season, rows = W.resolve(db, tg_id, data.get('season_id') or None, check_member=member, acquisition_mode='draft')
        seasons = [dict(id=row.id, name=row.name, status=row.status) for row in rows]
        if season is None:
            return dict(ok=True, season=None, seasons=seasons,
                        message='No draft is linked to your Telegram account. Owners and co-owners see their draft here.')
        # A visit settles an expired clock even if the bot is reconnecting.
        D.resolve_timeout(db, season)
        db.commit()
        now = W.stamp(datetime.utcnow())
        if data.get('version') and data['version'] == room.version(db, season, tg_id):
            return dict(ok=True, unchanged=True, now=now)
        return dict(ok=True, seasons=seasons, now=now,
                    **room.snapshot(db, season, tg_id, manage=W.admin_for(db, tg_id, season)))

    def stats(db, tg_id, data):
        from services import draft_room_stats
        season, _rows = W.resolve(db, tg_id, data.get('season_id'), check_member=member, acquisition_mode='draft')
        if season is None:
            raise A.AuctionError('Choose a draft first.')
        return dict(ok=True, **draft_room_stats.table(db, season, str(data.get('scope') or '')[:20]))

    def act(db, tg_id, data):
        from services import draft_room as room, draft_room_trades as trades
        from services.franchise_draft_web import perform
        season, _rows = W.resolve(db, tg_id, data.get('season_id'), check_member=member, acquisition_mode='draft')
        if season is None:
            raise A.AuctionError('Choose a draft first.')
        if data.get('action') == 'star':
            result = room.star(db, season, tg_id, W.integer(data.get('lot_id'), 'Player', 1), W.boolean(data.get('on'), 'Shortlist'))
        elif data.get('action') == 'queue':
            wanted = data.get('lot_ids')
            if not isinstance(wanted, list):
                raise A.AuctionError('Send the players of your pick list.')
            result = room.queue(db, season, tg_id, [W.integer(value, 'Player', 1) for value in wanted[:200]])
        elif data.get('action') in trades.ACTIONS:
            result = trades.perform(db, season, tg_id, data)
        elif data.get('action') in ACTIONS:
            result = perform(db, season, tg_id, data)
        else:
            raise A.AuctionError('Choose a valid draft action.')
        db.commit()
        return dict(ok=True, **result)

    def run(work):
        from database import get_session
        if request.content_length and request.content_length > 100_000:
            return dict(ok=False, message='That request is too large.'), 413
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return dict(ok=False, message='Send a JSON object.'), 400
        tg_id = identify()
        if not tg_id:
            return dict(ok=False, error='login', message='Open the Draft Room from the bot in Telegram, or sign in on the website.'), 401
        db = get_session()
        try:
            return blocked(db, tg_id) or work(db, tg_id, data)
        except W.AccessError as exc:
            db.rollback()
            return dict(ok=False, error='forbidden', message=str(exc)), 403
        except A.AuctionError as exc:
            db.rollback()
            return dict(ok=False, error='rule', message=W.plain(str(exc))), 400
        except (ValueError, TypeError, KeyError):
            db.rollback()
            logger.info('Invalid Draft Room input', exc_info=True)
            return dict(ok=False, error='invalid', message='Check your choice and try again.'), 400
        except (IntegrityError, OperationalError):
            db.rollback()
            logger.warning('Draft Room database conflict', exc_info=True)
            return dict(ok=False, error='busy', message='The draft just changed. Refresh and try again.'), 409
        except Exception:
            db.rollback()
            logger.exception('Draft Room request failed')
            return dict(ok=False, error='internal', message='Something went wrong. Refresh and try again.'), 500
        finally:
            db.close()

    def api(work):
        def endpoint():
            response = app.make_response(run(work))
            response.headers['Cache-Control'] = 'no-store'
            # A few hundred players and all their seasons: a tenth of the size.
            if len(response.get_data()) > 20_000 and 'gzip' in request.headers.get('Accept-Encoding', ''):
                response.set_data(gzip.compress(response.get_data(), 5))
                response.headers['Content-Encoding'] = 'gzip'
                response.headers['Vary'] = 'Accept-Encoding'
            return response
        return csrf_exempt(endpoint)

    def page():
        response = app.make_response(render_template('draft_room.html'))
        response.headers['Cache-Control'] = 'no-store'
        # Telegram Web shows Mini Apps in a frame.
        response.headers['Content-Security-Policy'] = "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org"
        return response

    def face(player_id):
        from database import get_session
        from models import Player
        db = get_session()
        try:
            path = db.query(Player.image_url).filter(Player.id == player_id, Player.is_active.is_(True)).scalar()
        finally:
            db.close()
        if not path:
            return Response(status=404)
        if not faces.acquire(timeout=5):
            return Response(status=503, headers={'Retry-After': '2'})
        try:
            data = _face(player_id, path)
        except Exception:
            logger.warning('Draft Room portrait failed', exc_info=True)
            data = None
        finally:
            faces.release()
        if data is None:
            return Response(status=404)
        return Response(data, mimetype='image/webp', headers={'Cache-Control': 'public, max-age=3600',
                                                              'X-Content-Type-Options': 'nosniff'})

    app.add_url_rule('/draft-room', 'draft_room_page', page)
    app.add_url_rule('/draft-room/face/<int:player_id>', 'draft_room_face', face)
    app.add_url_rule('/api/draft-room', 'draft_room_read', api(read), methods=['POST'])
    app.add_url_rule('/api/draft-room/stats', 'draft_room_stats', api(stats), methods=['POST'])
    app.add_url_rule('/api/draft-room/action', 'draft_room_action', api(act), methods=['POST'])
