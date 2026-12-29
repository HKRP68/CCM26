"""Committed tournament results and ceremonies, one photo/caption per channel.

An outbox retries each destination independently. A Super Over result is one
media group: match summary first (with caption), Super Over scorecard second.
"""
import asyncio
import io
import json
import logging
import re
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

OFFICIAL_LINKS = ('📢 Join our Official Channel: @cricmasterultra\n'
                  '💬 Join our Official Group: @cmugames')


def channels(tour):
    try:
        raw = json.loads(tour.channels_json or '[]')
        return raw if isinstance(raw, list) else []
    except (TypeError, ValueError):
        return []


def result_channels(tour, *, played_in=None):
    """Where a match result with its summary goes: the channels of the list, and the
    channel an admin chose for the news (``services.news_place``). Never the chat
    the match was played in, which has it already, and no channel twice."""
    from sqlalchemy.orm import object_session
    result, news = channels(tour), getattr(tour, 'news_chat_id', None)
    if news:
        from models import BotChat
        session = object_session(tour)
        known = session.query(BotChat.username).filter_by(chat_id=news).scalar() if session is not None else None
        if str(news) not in result and '@' + str(known or '').lstrip('@').lower() not in result:
            result.append(str(news))
    return [place for place in result if str(place) != str(played_in)]


def simulation_destinations(tour, fixture):
    """Full simulations have no live chat; deliver to the tournament group too."""
    result = result_channels(tour)
    group = getattr(tour, 'news_chat', None)
    if fixture.scorecard_json and group and str(group) not in result:
        result.append(str(group))
    return result


def set_channels(tour, raw):
    values = re.split(r'[\s,;]+', raw.strip()) if isinstance(raw, str) else raw
    result = []
    for value in values or []:
        value = str(value).strip()
        if not value:
            continue
        if re.fullmatch(r'@[A-Za-z][A-Za-z0-9_]{4,31}', value):
            value = value.lower()
        elif re.fullmatch(r'-100\d+', value):
            value = str(int(value))
        else:
            raise ValueError(f'Invalid channel {value}. Use @channelname or a -100… channel ID.')
        if value not in result:
            result.append(value)
    tour.channels_json = json.dumps(result)
    return result


def _short(value, limit):
    text = str(value or '—')
    return text if len(text) <= limit else text[:limit-1] + '…'


def _overs(balls):
    balls = int(balls or 0)
    return f'{balls // 6}.{balls % 6}' if balls % 6 else str(balls // 6)


def match_caption(tour, fixture, state, result, *, super_over=None):
    from handlers.cipl_play import _cipl_potm_select
    from services.match_broadcast import play_match_url
    a = state.get('inn1_bat_team') or state.get('bowl_team_name') or 'Team 1'
    b = state.get('bat_team_name') or 'Team 2'
    winner = result.get('winner')
    potm = state['simulated_potm'] if 'simulated_potm' in state else _cipl_potm_select(state, winner)
    match_id = state.get('match_id') or fixture.match_id
    match_link = play_match_url(match_id, state.get('chat_id')) if match_id else None
    from services.warmups import label
    stage = 'FINAL MATCH 🏆' if fixture.stage == 'final' else (label(state) or f'MATCH {fixture.match_no or fixture.id}').upper()
    if getattr(fixture, 'rivalry', False):
        stage += ' · 🔥 RIVALRY'
    def build(limit=70, detail=True):
        name = lambda value: _short(value, limit)
        lines = [f'🏏 {name(tour.name)} — {stage}', f'{name(a)} vs {name(b)}', '']
        if getattr(fixture, 'is_simulated', False):
            lines += ['SIMULATED RESULT', '']
        if super_over:
            lines.append('🤝 MATCH TIED — SUPER OVER THRILLER! ⚡')
        elif result.get('tie'):
            lines.append('🤝 MATCH TIED!')
        lines += [f'🔴 {name(a)}: {fixture.inn1_runs}/{fixture.inn1_wickets} ({_overs(fixture.inn1_balls)} Overs)',
                  f'🔴 {name(b)}: {fixture.inn2_runs}/{fixture.inn2_wickets} ({_overs(fixture.inn2_balls)} Overs)']
        if super_over:
            if detail:
                lines += ['', '💥 Scores level after both innings — a nail-biting Super Over!']
            for index, innings in enumerate(super_over.get('so_innings') or []):
                if index % 2 == 0:
                    number = index // 2 + 1
                    lines += ['', '⚡ SUPER OVER RESULT' if number == 1 else f'⚡ SUPER OVER {number} RESULT']
                lines.append(f"🔴 {name(innings['team'])}: {innings['runs']}/{innings['wickets']} ({innings.get('overs', '—')} Overs)")
        if winner:
            phrase = result.get('margin_text') or f"won by {result.get('margin', 0)} {result.get('margin_type', '')}"
            lines += ['', f'🏆 {name(winner)} {phrase.upper()}!']
        if potm:
            bat, bowl = potm.get('bat') or {}, potm.get('bowl') or {}
            lines += ['', f"⭐ PLAYER OF THE MATCH: {name(potm['name'])}"]
            if bat.get('balls'):
                star = '' if bat.get('out') else '*'
                lines.append(f"🏏 {bat.get('runs', 0)} ({bat['balls']} balls){star} | 💥 SR: {bat.get('runs', 0)*100/bat['balls']:.1f}")
            if bowl.get('wickets'):
                lines.append(f"🎯 {bowl['wickets']}/{bowl.get('runs', 0)}")
        if fixture.stage == 'final' and winner:
            lines += ['', f'👑 {name(winner).upper()} — CHAMPIONS' + (' IN A THRILLER! 🏆' if super_over else '! 🏆')]
        if match_link:
            lines += ['', '📲 Tap to view full match:', match_link]
        lines += ['', OFFICIAL_LINKS]
        return '\n'.join(lines)
    caption = build()
    for limit in (48, 32, 20):
        if len(caption.encode('utf-16-le')) // 2 <= 1024:
            return caption
        caption = build(limit, detail=False)
    return caption


def fallback_card(text):
    """A reliable image fallback; channels never split awards into text-only posts."""
    from PIL import Image, ImageDraw, ImageFont
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    try:
        font = ImageFont.truetype(str(root / 'assets/fonts/Lato-Italic.ttf'), 32)
    except OSError:
        font = ImageFont.load_default(size=30)
    probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    lines = []
    for paragraph in text.splitlines():
        current = ''
        for word in paragraph.split():
            candidate = f'{current} {word}'.strip()
            if current and probe.textlength(candidate, font=font) > 1110:
                lines.append(current); current = word
            else:
                current = candidate
        lines.append(current)
    canvas = Image.new('RGB', (1200, max(500, 100+len(lines)*46)), '#101827')
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((20, 20, 1180, canvas.height-20), outline='#f6c65a', width=3)
    for i, line in enumerate(lines):
        draw.text((45, 50+i*46), line, fill='#f6c65a' if i == 0 else '#f4f5fa', font=font)
    output = io.BytesIO(); canvas.save(output, format='PNG')
    return output.getvalue()


def _caption_image(caption, photo):
    """Very long histories live on the image, preserving Telegram's caption limit."""
    if len(caption.encode('utf-16-le')) // 2 <= 1024:
        return caption, photo
    from PIL import Image
    a = Image.open(io.BytesIO(photo)).convert('RGB')
    b = Image.open(io.BytesIO(fallback_card(caption))).convert('RGB')
    width = max(a.width, b.width)
    combined = Image.new('RGB', (width, a.height+b.height), '#101827')
    combined.paste(a, ((width-a.width)//2, 0)); combined.paste(b, ((width-b.width)//2, a.height))
    combined.thumbnail((1600, 7800))
    out = io.BytesIO(); combined.save(out, format='PNG')
    short = '🏏 Tournament result — full summary on the scorecard.'
    _, marker, link = caption.rpartition('\n\n📲 Tap to view full match:\n')
    if marker:
        short += marker + link.split('\n', 1)[0]
    if '@cricmasterultra' in caption or '@cmugames' in caption:
        short += '\n\n' + OFFICIAL_LINKS
    return short, out.getvalue()


def queue(session, tour, event_key, kind, caption, photo, *, extra_photo=None, media_ref=None, parse_mode=None, skip_chat=None, destinations=None):
    from models import TournamentChannelPost
    from sqlalchemy.exc import IntegrityError
    photo = photo or fallback_card(re.sub(r'<[^>]+>', '', caption))
    caption, photo = _caption_image(caption, photo)
    rows = []
    for channel in (channels(tour) if destinations is None else destinations):
        if str(channel) == str(skip_chat):
            continue
        ident = dict(tournament_id=tour.id, event_key=event_key, chat_id=channel)
        existing = session.query(TournamentChannelPost).filter_by(**ident).first()
        if existing:
            rows.append(existing); continue
        try:
            with session.begin_nested():
                row = TournamentChannelPost(**ident, kind=kind, caption=caption, photo=photo,
                    extra_photo=extra_photo, media_ref=media_ref, parse_mode=parse_mode, status='pending', attempts=0)
                session.add(row); session.flush(); rows.append(row)
        except IntegrityError:
            rows.append(session.query(TournamentChannelPost).filter_by(**ident).one())
    return rows


def super_over_image(so):
    """Include every Super Over round, with its own scores and result label."""
    from handlers.super_over import _build_super_over_card
    from PIL import Image
    innings = so.get('so_innings') or []
    cards = []
    for index in range(0, len(innings)-1, 2):
        pair = innings[index:index+2]
        current = dict(so, so_innings=pair, so_number=index//2+1)
        if index+2 < len(innings):
            current.update(_winner_uid=None, _margin_text='Super Over tied')
        try:
            photo = _build_super_over_card(current)
        except Exception:
            logger.exception('Super Over round image failed')
            photo = None
        if not photo:
            text = '\n'.join(f"{d['team']}: {d['runs']}/{d['wickets']} ({d.get('overs', '—')})" for d in pair)
            photo = fallback_card(f'SUPER OVER {index//2+1}\n'+text)
        cards.append(Image.open(io.BytesIO(photo)).convert('RGB'))
    if not cards:
        return fallback_card('SUPER OVER RESULT')
    width = max(c.width for c in cards)
    image = Image.new('RGB', (width, sum(c.height for c in cards)), '#101827')
    offset = 0
    for card in cards:
        image.paste(card, ((width-card.width)//2, offset)); offset += card.height
    image.thumbnail((1600, 7800))
    out = io.BytesIO(); image.save(out, format='PNG')
    return out.getvalue()


def _played(session, tour, state):
    """What was recorded of this match: a fixture, or a warm-up match."""
    from models import TournamentMatch, TournamentWarmup
    if state.get('tournament_id'):
        return session.query(TournamentMatch).filter_by(tournament_id=tour.id, match_id=state.get('match_id'), status='completed').first()
    row = session.query(TournamentWarmup).filter_by(tournament_id=tour.id, match_id=state.get('match_id'), status='completed').first()
    if row is None:
        return None
    from types import SimpleNamespace
    figures = ('inn1_runs', 'inn1_wickets', 'inn1_balls', 'inn2_runs', 'inn2_wickets', 'inn2_balls')
    return SimpleNamespace(id=row.id, match_id=row.match_id, match_no=row.no, stage='warmup', season_number=None, is_simulated=False,
                           **{name: getattr(row, name) for name in figures})


async def publish_match(context, state, result, *, photo=None, super_over=None):
    from services.warmups import look
    if not look(state):
        return
    def prepare():
        from database import get_session
        from models import Tournament
        session = get_session()
        try:
            tour = session.get(Tournament, look(state))
            places = result_channels(tour, played_in=state.get('chat_id')) if tour is not None else []
            if not places:
                return []
            fixture = _played(session, tour, state)
            if fixture is None:
                return []
            caption = match_caption(tour, fixture, state, result, super_over=super_over)
            image = photo
            if not image:
                try:
                    from handlers.cipl_play import _build_cipl_summary_image
                    summary_state = dict(state)
                    if fixture.season_number is not None:
                        summary_state['tournament_season_number'] = fixture.season_number
                    image = _build_cipl_summary_image(summary_state, result)
                except Exception:
                    logger.exception('Channel summary render failed for match %s', state.get('match_id'))
            extra = super_over_image(super_over) if super_over else None
            rows = queue(session, tour, f"match:{state['match_id']}", 'match', caption, image, extra_photo=extra, destinations=places)
            ids = [r.id for r in rows]; session.commit(); return ids
        except Exception:
            session.rollback(); raise
        finally:
            session.close()
    try:
        ids = await asyncio.to_thread(prepare)
        if ids:
            await dispatch(context, ids=ids)
    except Exception:
        logger.exception('Tournament channel publication failed for match %s', state.get('match_id'))


async def dispatch(context, *, ids=None):
    from database import get_session
    from models import Tournament, TournamentHonour, TournamentMatch, TournamentChannelPost as Post
    from services.tournament_awards import CEREMONY_AWARDS
    from sqlalchemy import or_
    from telegram import InputMediaPhoto
    from telegram.error import BadRequest

    def current_simulation(session, row, tour):
        try:
            fid = int(row.event_key.split(':', 2)[1])
        except (ValueError, IndexError):
            return None
        fixture = session.get(TournamentMatch, fid)
        if (tour is None or fixture is None or fixture.tournament_id != tour.id
                or fixture.status != 'completed' or not fixture.is_simulated
                or fixture.completed_at is None
                or row.event_key != _simulation_event_key(fixture) + (':report' if row.kind == 'sim_report' else '')):
            return None
        return fixture

    def cancel(row):
        row.status = 'cancelled'
        row.photo = b''
        row.extra_photo = None
        row.media_ref = None

    def claim():
        session = get_session()
        try:
            now = datetime.utcnow()
            session.query(Post).filter(Post.status == 'sending', Post.claimed_at < now-timedelta(minutes=5)).update({'status':'pending'}, synchronize_session=False)
            query = session.query(Post).filter(Post.status == 'pending', or_(Post.next_attempt_at.is_(None), Post.next_attempt_at <= now)).order_by(Post.id)
            if ids is not None:
                query = query.filter(Post.id.in_(ids))
            items = []
            for row in query.limit(50):
                tour = session.get(Tournament, row.tournament_id)
                obsolete = False
                if row.kind == 'ceremony' and row.event_key.startswith('award:'):
                    honour = session.get(TournamentHonour, int(row.event_key.split(':', 1)[1]))
                    obsolete = honour is None or honour.award not in CEREMONY_AWARDS
                if tour and row.kind in ('intel_progress', 'intel_reminder'):
                    from services.tournament_pulse import current_publication
                    obsolete = not current_publication(session, tour, row)
                summary_payload = None
                full_package = None
                requires_package = False
                allowed = result_channels(tour) if tour else []
                if row.kind in ('match', 'sim_report') and row.event_key.startswith('fixture:') and ':sim:' in row.event_key:
                    # Snapshot the committed fixture before releasing the claim
                    # transaction. A removed/replayed result must not publish.
                    fixture = current_simulation(session, row, tour)
                    if fixture is None:
                        obsolete = True
                    else:
                        allowed = simulation_destinations(tour, fixture)
                        summary_payload = _fixture_result_payload(session, tour, fixture)[2]
                        if fixture.scorecard_json:
                            requires_package = True
                            try:
                                full_package = _simulation_package(session, tour, fixture)
                            except Exception:
                                logger.exception('Could not build simulated scorecard for %s', fixture.id)
                if not tour or row.chat_id not in allowed or obsolete:
                    cancel(row)
                    continue
                if row.kind == 'ceremony' and session.query(Post.id).filter(Post.tournament_id == row.tournament_id,
                    Post.chat_id == row.chat_id, Post.kind == 'ceremony', Post.id < row.id, Post.status.in_(('pending','sending'))).first():
                    continue
                claimed = session.query(Post).filter_by(id=row.id, status='pending').update({'status':'sending', 'claimed_at':now}, synchronize_session=False)
                if claimed:
                    items.append(dict(id=row.id, chat_id=row.chat_id, caption=row.caption, photo=row.photo,
                        extra=row.extra_photo, ref=row.media_ref, parse_mode=row.parse_mode,
                        summary_payload=summary_payload, event_key=row.event_key,
                        full_package=full_package, requires_package=requires_package, kind=row.kind,
                        claimed_at=now))
            session.commit(); return items
        finally:
            session.close()

    def revalidate_simulation(item):
        """Re-read the committed attempt after slow rendering, before sending."""
        session = get_session()
        try:
            row = session.get(Post, item['id'], with_for_update=True)
            # Do not cancel or finish a different worker's newer claim.
            if (row is None or row.status != 'sending'
                    or row.claimed_at != item['claimed_at']
                    or row.event_key != item['event_key']):
                return False
            tour = session.get(Tournament, row.tournament_id)
            fixture = current_simulation(session, row, tour)
            if (fixture is None or row.chat_id not in simulation_destinations(tour, fixture)):
                cancel(row)
                session.commit()
                return False
            return True
        finally:
            session.close()

    def finish(item, messages=None, error=None):
        session = get_session()
        try:
            row = session.get(Post, item['id'])
            if row and (not item.get('summary_payload') or
                        (row.status == 'sending' and row.claimed_at == item['claimed_at']
                         and row.event_key == item['event_key'])):
                row.attempts += 1
                row.last_error = str(error)[:500] if error else None
                if error:
                    row.status = 'pending'
                    row.next_attempt_at = datetime.utcnow() + timedelta(seconds=min(900, 30*2**min(row.attempts, 5)))
                else:
                    row.status = 'sent'; row.sent_at = datetime.utcnow()
                    row.message_ids_json = json.dumps([getattr(m, 'message_id', None) for m in messages or []])
                    # Media is only needed while delivery is pending. Official
                    # match cards remain in the existing scorecard archive.
                    row.photo = b''; row.extra_photo = None; row.media_ref = None
            session.commit()
        finally:
            session.close()
    for item in await asyncio.to_thread(claim):
        chat_id = int(item['chat_id']) if item['chat_id'].startswith('-') else item['chat_id']
        try:
            package = item.get('full_package')
            if item.get('requires_package') and not package:
                raise RuntimeError('Committed simulated scorecard is unavailable or inconsistent')
            if item['kind'] == 'sim_report':
                if not package:
                    raise RuntimeError('Committed simulated report is unavailable or inconsistent')
                if not await asyncio.to_thread(revalidate_simulation, item):
                    continue
                message = await context.bot.send_document(chat_id=chat_id,
                    document=io.BytesIO(package['report'].encode('utf-8')),
                    filename=f"SimulatedFixture{package['summary']['fixture_id']}.txt",
                    caption='📋 Full simulated match · scorecard and ball-by-ball log')
                await asyncio.to_thread(finish, item, messages=[message])
                continue
            if package:
                # The summary and four innings cards are one album, so a failed
                # send can retry without duplicating individual cards.
                photos = await asyncio.to_thread(_render_simulation_album, package, item['caption'])
                if not await asyncio.to_thread(revalidate_simulation, item):
                    continue
                messages = await context.bot.send_media_group(chat_id=chat_id, media=[
                    InputMediaPhoto(io.BytesIO(photo), caption=item['caption'] if i == 0 else None)
                    for i, photo in enumerate(photos)])
                await asyncio.to_thread(finish, item, messages=messages)
                continue
            if item.get('summary_payload'):
                # The web transaction already saved a lightweight fallback
                # card. Upgrade it to the normal styled card after commit,
                # outside both the web worker and the DB claim transaction.
                try:
                    from services.scorecard_delivery import render_card, CARD_SUMMARY
                    rendered = await asyncio.to_thread(render_card, CARD_SUMMARY,
                                                       item['summary_payload'])
                    if rendered and not item['caption'].startswith('🏏 Tournament result — full summary'):
                        item['photo'] = rendered
                except Exception:
                    logger.exception('Deferred simulated summary failed for post %s', item['id'])
                # Even if rendering failed and we use the fallback, the
                # fixture may have been removed or replaced while rendering.
                if not await asyncio.to_thread(revalidate_simulation, item):
                    continue
            if item['extra']:
                messages = await context.bot.send_media_group(chat_id=chat_id, media=[
                    InputMediaPhoto(io.BytesIO(item['photo']), caption=item['caption'], parse_mode=item['parse_mode']),
                    InputMediaPhoto(io.BytesIO(item['extra']))])
            else:
                try:
                    message = await context.bot.send_photo(chat_id=chat_id, photo=item['ref'] or io.BytesIO(item['photo']),
                        caption=item['caption'], parse_mode=item['parse_mode'])
                except BadRequest:
                    if not item['ref']:
                        raise
                    message = await context.bot.send_photo(chat_id=chat_id, photo=io.BytesIO(item['photo']),
                        caption=item['caption'], parse_mode=item['parse_mode'])
                messages = [message]
            await asyncio.to_thread(finish, item, messages=messages)
        except Exception as exc:
            await asyncio.to_thread(finish, item, error=exc)
            logger.warning('Channel post %s failed: %s', item['id'], exc)


async def publication_job(context):
    try:
        await dispatch(context)
    except Exception:
        logger.exception('Tournament channel delivery job failed')


def _simulation_event_key(fixture):
    # A new simulation after an admin removes a result gets its own publication;
    # pending posts from the previous attempt become obsolete.
    return f'fixture:{fixture.id}:sim:{fixture.completed_at.isoformat()}'


def _fixture_result_payload(session, tour, fixture):
    from models import TournamentTeam
    a = session.get(TournamentTeam, fixture.team1_id)
    b = session.get(TournamentTeam, fixture.team2_id)
    winner = session.get(TournamentTeam, fixture.winner_team_id) if fixture.winner_team_id else None
    state = dict(inn1_bat_team=a.name if a else 'Team 1', bat_team_name=b.name if b else 'Team 2')
    chasing = fixture.winner_team_id == fixture.team2_id
    margin = max(0, 10-int(fixture.inn2_wickets or 0)) if chasing else max(0, int(fixture.inn1_runs or 0)-int(fixture.inn2_runs or 0))
    result = dict(tie=not winner, winner=winner.name if winner else None, margin=margin,
                  margin_type='wickets' if chasing else 'runs')
    payload = dict(inn1_team=state['inn1_bat_team'], inn2_team=state['bat_team_name'],
            inn1_runs=fixture.inn1_runs, inn1_wickets=fixture.inn1_wickets, inn1_overs=_overs(fixture.inn1_balls),
            inn2_runs=fixture.inn2_runs, inn2_wickets=fixture.inn2_wickets, inn2_overs=_overs(fixture.inn2_balls),
            winner_name=result['winner'] or 'Match Tied', win_margin_text=fixture.result_text or '',
            overs_total=tour.overs, tournament_id=tour.id, season_number=fixture.season_number,
            fixture_id=fixture.id, match_no=fixture.match_no, stadium=fixture.venue, pitch_type=fixture.pitch_type)
    return state, result, payload


def _simulation_package(session, tour, fixture):
    from models import TournamentTeam
    from services.tournament_simulation_cards import build
    first = session.get(TournamentTeam, fixture.team1_id)
    second = session.get(TournamentTeam, fixture.team2_id)
    return build(tour, fixture, first, second) if first and second else None


def _render_simulation_album(package, caption):
    from services import scorecard_delivery as sd
    cards = [dict(card_type=sd.CARD_SUMMARY, innings=0, payload=package['summary']),
             *package['cards']]
    photos = []
    for card in cards:
        try:
            photo = sd.render_card(card['card_type'], card['payload'])
        except Exception:
            logger.exception('Simulated %s card render failed', card['card_type'])
            photo = None
        if not photo:
            # Even a renderer failure must retain the actual player figures.
            text = sd.text_scorecard([card]) or caption
            photo = fallback_card(re.sub(r'<[^>]+>', '', text))
        photos.append(photo)
    return photos


def queue_fixture_result(session, fixture):
    """Manual/deadline results share the same destinations after their commit."""
    from models import Tournament
    tour = session.get(Tournament, fixture.tournament_id)
    if not tour:
        return []
    destinations = simulation_destinations(tour, fixture) if fixture.is_simulated else result_channels(tour)
    if not destinations:
        return []
    state, result, payload = _fixture_result_payload(session, tour, fixture)
    if fixture.is_simulated and fixture.scorecard_json:
        package = _simulation_package(session, tour, fixture)
        if not package:
            raise ValueError('Simulated player evidence does not reconcile with the fixture.')
        state['simulated_potm'] = package['potm']
        caption = match_caption(tour, fixture, state, result)
        key = _simulation_event_key(fixture)
        rows = queue(session, tour, key, 'match', caption, None, destinations=destinations)
        rows += queue(session, tour, key + ':report', 'sim_report',
                      'Full simulated match report', rows[0].photo if rows else None,
                      destinations=destinations)
        return rows
    caption = match_caption(tour, fixture, state, result)
    if fixture.is_simulated:
        return queue(session, tour, _simulation_event_key(fixture),
                     'match', caption, None, destinations=destinations)
    photo = None
    try:
        from services.scorecard_delivery import render_card, CARD_SUMMARY
        photo = render_card(CARD_SUMMARY, payload)
    except Exception:
        logger.exception('Manual match summary render failed for fixture %s', fixture.id)
    return queue(session, tour, f'fixture:{fixture.id}', 'match', caption, photo, destinations=destinations)
