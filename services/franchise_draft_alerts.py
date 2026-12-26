"""Private messages from the franchise bot: you're next, your turn, 2 minutes left.

Sent by the draft clock after the group has its message. An alert is claimed in
the database before it is sent, so neither a restart nor a second process can
repeat it. Telegram only lets the bot write to people who have started it once;
everybody else is skipped quietly, and the organiser can see who they are.
"""
import asyncio
import logging
import os
import re
from datetime import datetime, timedelta
from html import escape

from sqlalchemy.exc import IntegrityError
from telegram.error import BadRequest, Forbidden, RetryAfter

from models import AuctionEvent, FranchiseBotReach, FranchiseDraftAlert, FranchiseDraftTurn
from services import auction_service as A, franchise_draft as D, franchise_draft_preseason as PS, franchise_draft_queue as Q

logger = logging.getLogger(__name__)

LAST_CALL = 120              # seconds left when the last alert goes out
LAST_CALL_FROM = 180         # shorter turns get no last alert, it would follow "your turn" at once
CHECK_AGAIN = timedelta(minutes=5)
CHECKS_PER_TICK = 4
_wait_until = {}             # season id -> Telegram asked for a break until then


def _span(seconds):
    minutes = max(1, round(seconds / 60))
    if minutes < 90:
        return f'{minutes} {"minute" if minutes == 1 else "minutes"}'
    return f'{round(minutes / 60)} hours'


def due(db, season, now):
    """``[(keys, team, text)]``: alerts for this moment, already sent or not."""
    if season.status == A.STATUS_SETUP:
        return _retention_reminders(db, season, now)
    team = D.turn(db, season) if season.status == A.STATUS_LIVE else None
    if team is None:
        return []
    draft = D.get_draft(db, season)
    # Resuming or undoing calls the team again; nothing else repeats a turn.
    called = (db.query(AuctionEvent.id).filter(AuctionEvent.season_id == season.id,
              AuctionEvent.kind.in_(('fd_started', 'fd_resumed', 'fd_undo'))).order_by(AuctionEvent.id.desc()).limit(1).scalar() or 0)
    # A team ending its draft early is journalled too, but starts nobody's turn.
    played = (db.query(FranchiseDraftTurn.number).filter(FranchiseDraftTurn.season_id == season.id,
              FranchiseDraftTurn.kind.in_(('pick', 'skip', 'timeout'))).order_by(FranchiseDraftTurn.number.desc()).limit(1).scalar() or 0)
    turn = f'{called}:{played}:{team.id}'
    info = D.turn_info(db, season)
    left = (draft.pick_deadline_at - now).total_seconds() if draft.pick_deadline_at else None
    rows = []
    away = D.is_away(db, season, team)
    if left is None or left > 5:
        phase = 'Skipped-pick round' if info['catch_up'] else f'Round {info["round_no"]}'
        time = f'You have {_span(left)}.' if left is not None else 'There is no time limit.'
        rows.append(((f'turn:{turn}',) if left is None or left > LAST_CALL else (f'turn:{turn}', f'last:{turn}'), team,
                     f'🏏 <b>Your turn to pick</b>\n{escape(team.name)} · {phase} · {D._money(season, team.purse_remaining_lakh)} left\n\n'
                     f'{time} Pick in the Draft Room, or send <code>/dpick Player Name</code> in the draft group.'
                     + (' You missed your last turns, so this one is short and the bot picks when it ends. Pick now to get full turns back.' if away else '')))
        if left is not None and left <= LAST_CALL and D.turn_seconds(db, season) >= LAST_CALL_FROM:
            policy = D.timeout_policy_for(draft)
            after = {'skip': 'your pick moves to the end of the draft', 'auto': 'the bot picks the best player you can afford'}.get(
                policy, 'the draft pauses')
            if policy in ('skip', 'auto') and Q.ranked(db, season.id, team.id):
                after = 'the bot signs the first player you can take from your pick list'
            rows.append(((f'last:{turn}',), team, f'⏳ <b>{_span(left)} left</b>\nPick for {escape(team.name)} now. When the time is up, {after}.'))
    following = D.next_up(db, season)
    if following is not None and following.id != team.id:
        rows.append(((f'next:{turn}:{following.id}',), following,
                     f'⏭ <b>You’re next</b>\n{escape(team.name)} are picking now, then it is {escape(following.name)}.'
                     + (f' It can take up to {_span(left)}.' if left and left > 5 else '')))
    return rows


def _retention_reminders(db, season, now):
    cfg = PS.settings(db, season)
    end = PS.closes_at(cfg)
    if end is None or not PS.active(db, season):
        return []
    rows = []
    for hours, sent in (cfg.get('reminders') or {}).items():
        # The group got its reminder just now; the owners get theirs with it.
        if sent and timedelta() <= now - datetime.fromisoformat(sent) <= timedelta(minutes=30):
            for team in PS.without_retentions(db, season):
                rows.append(((f'keep:{cfg["closes_at"]}:{hours}:{team.id}',), team,
                             f'⏰ <b>Trade &amp; Retain closes in {_span((end - now).total_seconds())}</b>\n{PS.ist(end)}\n\n'
                             f'{escape(team.name)} have not retained anyone yet. If you want nobody back, you do not need to do anything.'))
    return rows


def _claim(db, season, keys):
    """True for the one caller that may send this alert."""
    fresh = set(keys) - {key for key, in db.query(FranchiseDraftAlert.key).filter(
        FranchiseDraftAlert.season_id == season.id, FranchiseDraftAlert.key.in_(keys))}
    if keys[0] not in fresh:
        return False
    season_id = season.id
    try:
        db.add_all([FranchiseDraftAlert(season_id=season_id, key=key) for key in fresh])
        db.commit()
        return True
    except IntegrityError:
        db.rollback()
        return False


def _note(db, tg_id, ok, now):
    row = db.get(FranchiseBotReach, tg_id)
    if row is None:
        row = FranchiseBotReach(tg_id=tg_id)
        db.add(row)
    row.ok, row.checked_at = ok, now


async def _try(call):
    """True: reached. False: this person has not started the bot. None: unknown."""
    try:
        await asyncio.wait_for(call, timeout=8)
        return True
    except Forbidden:
        return False
    except BadRequest as exc:
        if 'not found' in str(exc).lower():
            return False
        logger.warning('private draft alert refused: %s', exc)
        return None
    except RetryAfter:
        raise
    except Exception as exc:
        # Telegram exceptions can contain request URLs. Log only their type.
        logger.info('private draft alert not delivered (%s)', type(exc).__name__)
        return None


def _pause(exc, now):
    """Until when Telegram asked for a break."""
    delay = exc.retry_after
    return now + (delay if isinstance(delay, timedelta) else timedelta(seconds=float(delay)))


async def send_due(bot, db, season, *, now=None):
    """Send every alert that is due and has not been sent. Returns the number sent."""
    now = now or datetime.utcnow()
    if _wait_until.get(season.id, now) > now:
        return 0
    from telegram import InlineKeyboardMarkup
    from services.miniapp_buttons import draft_room_button
    sent = 0
    for keys, team, text in due(db, season, now):
        people = [tg_id for tg_id in D.owner_ids(team) if tg_id > 0]
        if not people or not _claim(db, season, keys):
            continue
        button = draft_room_button(season.id, is_private=True)
        extra = dict(reply_markup=InlineKeyboardMarkup([[button]])) if button else {}
        for tg_id in people:
            try:
                reached = await _try(bot.send_message(chat_id=tg_id, text=text, parse_mode='HTML', **extra))
            except RetryAfter as exc:
                _wait_until[season.id] = _pause(exc, now)
                break
            if reached is not None:
                _note(db, tg_id, reached, now)
            sent += bool(reached)
        db.commit()
    return sent


async def check_reach(bot, db, season, *, now=None):
    """Learn quietly who can be messaged, so nobody is surprised on draft day.

    "Typing" shows nothing to somebody who has not started the bot; Telegram
    just refuses it.
    """
    now = now or datetime.utcnow()
    if season.status not in (A.STATUS_SETUP, A.STATUS_LIVE, A.STATUS_PAUSED):
        return
    people = {tg_id for team in A.franchises(db, season.id) for tg_id in D.owner_ids(team) if tg_id > 0}
    known = {row.tg_id: row for row in db.query(FranchiseBotReach).filter(FranchiseBotReach.tg_id.in_(people))}
    waiting = [tg_id for tg_id in sorted(people) if tg_id not in known
               or not known[tg_id].ok and now - known[tg_id].checked_at >= CHECK_AGAIN]
    for tg_id in sorted(waiting, key=lambda value: known[value].checked_at if value in known else datetime.min)[:CHECKS_PER_TICK]:
        try:
            reached = await _try(bot.send_chat_action(chat_id=tg_id, action='typing'))
        except RetryAfter:
            break
        _note(db, tg_id, bool(reached), now)
    if waiting:
        db.commit()


def bot_link(season_id):
    """The franchise bot's private chat, or None when its name is not configured."""
    username = (os.getenv('FRANCHISE_AUCTION_BOT_USERNAME') or os.getenv('FRANCHISE_BOT_USERNAME') or '').strip().lstrip('@')
    return f'https://t.me/{username}?start=draft_{season_id}' if re.fullmatch(r'[A-Za-z0-9_]{5,32}', username) else None


def reaches(db, tg_id):
    row = db.get(FranchiseBotReach, tg_id)
    return bool(row and row.ok)


def unreachable_teams(db, season):
    """Teams where neither the owner nor a co-owner has started the bot."""
    teams = A.franchises(db, season.id)
    ok = {tg_id for tg_id, in db.query(FranchiseBotReach.tg_id).filter(FranchiseBotReach.ok.is_(True))}
    return [team for team in teams if not ok & set(D.owner_ids(team))]
