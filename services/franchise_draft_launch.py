"""Force start: close Trade & Retain, count down, call every owner, then start.

The countdown is stored with the draft, so a restart of the bot never loses it;
the draft clock starts the draft when its time comes. The checks that open a
draft run before anything is closed: a draft that cannot start changes nothing.

Owners are called in the group and in private. The main bot writes first,
because it is the one everybody has started; the franchise bot then covers
whoever the main bot could not reach.
"""
import asyncio
import logging
from datetime import datetime, timedelta
from html import escape

from services import auction_service as A, franchise_draft as D

logger = logging.getLogger(__name__)

KEY = 'force_start'
CHOICES = (5, 10)               # offered as buttons; the command takes 0 to LONGEST
LONGEST = 60
LAST_CALL = timedelta(seconds=60)
TAGGED_TOGETHER = 5             # teams per message, so that everybody named is notified
MAIN_BOT_FIRST = timedelta(seconds=30)
EVERY = 10                      # seconds between the main bot's looks
_main_waits = None              # Telegram asked the main bot for a break until then


# ── The countdown ────────────────────────────────────────────────────

def waiting(session, season):
    """The running countdown, or None."""
    draft = D.get_draft(session, season)
    row = D._loads(draft.settings_json, {}).get(KEY) if draft else None
    return row if row and season.status == A.STATUS_SETUP else None


def starts_at(session, season):
    row = waiting(session, season)
    return datetime.fromisoformat(row['at']) if row else None


def _store(session, season, row):
    draft = D._draft(session, season)
    options = D._loads(draft.settings_json, {})
    options.pop(KEY, None)
    if row:
        options[KEY] = row
    draft.settings_json = D._dump(options)


def drop(session, season):
    """Forget the countdown: the draft is starting, or was stopped."""
    if KEY in D._loads(D._draft(session, season).settings_json, {}):
        _store(session, season, None)


def refuse_while_counting(session, season):
    if waiting(session, season):
        raise A.AuctionError('The draft is about to start. Stop the countdown first: /dforcestart cancel')


def whole_minutes(value):
    text = str(value).strip().lower().removesuffix('minutes').removesuffix('min').removesuffix('m').strip()
    if text in ('now', '0'):
        return 0
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= LONGEST:
        raise A.AuctionError(f'Choose now, or 1 to {LONGEST} minutes. Example: /dforcestart 5')
    return int(text)


def _span(minutes):
    return f'{minutes} {"minute" if minutes == 1 else "minutes"}'


def first_teams(session, season):
    """Round 1 in order, without squads that retention already filled."""
    rounds = int(D._draft(session, season).rounds)
    return [team for team in D.round_order(session, season, 1) if int(team.squad_size or 0) < rounds]


def begin(session, season, minutes, *, by_tg_id=None, now=None, audit_actor=None):
    """Close Trade & Retain and start the draft in ``minutes``; 0 starts it at once."""
    from services import franchise_draft_admin as M, franchise_draft_preseason as PS
    D._manager(session, by_tg_id)
    minutes, now = whole_minutes(minutes), now or datetime.utcnow()
    actor = by_tg_id if audit_actor is None else audit_actor
    if D.started(session, season):
        raise A.AuctionError('This draft has already started.')
    D._claim(session, season)
    if D.started(session, season):
        raise A.AuctionError('This draft has already started.')
    changed, closing = waiting(session, season), PS.active(session, season)
    if closing:
        PS.close(session, season, actor=actor, quiet=True)
    else:
        PS.settle(session, season, now)
    check = M.readiness(session, season)
    if not check['ready']:
        raise A.AuctionError('The draft cannot start yet, so nothing was changed.\n' + '\n'.join('• ' + line for line in check['errors'][:10]))
    if minutes == 0:
        return D.start(session, season, by_tg_id=by_tg_id, now=now, _audit_actor=actor)
    ends = (now + timedelta(minutes=minutes)).replace(microsecond=0)
    _store(session, season, dict(at=ends.isoformat(), since=now.isoformat(), minutes=minutes, by=actor,
                                 told=minutes < 2))    # with one minute, the announcement is the last call
    session.flush()
    _announce(session, season, minutes, closing=closing, changed=bool(changed), by_tg_id=by_tg_id)


def _announce(session, season, minutes, *, closing, changed, by_tg_id):
    from services import franchise_draft_preseason as PS
    teams, first = A.franchises(session, season.id), first_teams(session, season)
    order = ', then '.join(f'<b>{escape(team.name)}</b>' for team in first[:3])
    head = (f'⏳ <b>{"New countdown: the" if changed else "The"} draft starts in {_span(minutes)}</b>\n'
            f'{escape(season.name)}\n\n'
            + ('🔒 Trade &amp; Retain is closed. Everyone not retained is in the draft pool.\n' if closing else '')
            + (f'🥇 First to pick: {order}.\n' if order else '')
            + '📝 Open the Draft Room now, look at the pool and fill your pick list.')
    groups = [teams[n:n + TAGGED_TOGETHER] for n in range(0, len(teams), TAGGED_TOGETHER)]
    for n, group in enumerate(groups):
        called = '\n'.join(f'• <b>{escape(team.name)}</b> {PS.owner_tags(session, team)}' for team in group)
        text = f'{head}\n\n📣 <b>Owners, get ready</b>\n{called}' if n == 0 else f'📣 <b>Owners, get ready ({n + 1}/{len(groups)})</b>\n{called}'
        D._event(session, season, 'fd_countdown' if n == 0 else 'fd_countdown_call', text, by_tg_id=by_tg_id)


def stop(session, season, *, by_tg_id=None):
    D._manager(session, by_tg_id)
    if not waiting(session, season):
        raise A.AuctionError('No countdown is running.')
    D._claim(session, season)
    if not waiting(session, season):
        raise A.AuctionError('The countdown has just ended. Open /draft.')
    _store(session, season, None)
    from services import franchise_draft_preseason as PS
    D._event(session, season, 'fd_countdown_stopped', '✋ <b>The countdown was stopped</b>\nThe draft does not start yet.'
             + (' Trade &amp; Retain stays closed unless the organiser opens it again.' if PS.settings(session, season) else ''),
             by_tg_id=by_tg_id)


def settle(session, season, now=None):
    """Start the draft when the countdown ends. Driven by the bot's clock."""
    now = now or datetime.utcnow()

    def due():
        row = waiting(session, season)
        if row is None:
            return None, False, False
        ends = datetime.fromisoformat(row['at'])
        return row, now >= ends, not row.get('told') and now >= ends - LAST_CALL
    row, over, last_call = due()
    if row is None or not (over or last_call):
        return
    try:
        D._claim(session, season)
    except A.AuctionError:
        return  # Somebody else changed the draft; the next look settles it.
    row, over, last_call = due()
    if over:
        try:
            with session.begin_nested():
                D.start(session, season, now=now, _audit_actor=row.get('by'))
        except A.AuctionError as exc:
            _store(session, season, None)
            D._event(session, season, 'fd_countdown_stopped', '⚠️ <b>The draft could not start</b>\n'
                     f'{escape(str(exc))}\n\nA Draft Admin fixes this, then sends /dforcestart again.')
    elif last_call:
        _store(session, season, dict(row, told=True))
        from services import franchise_draft_preseason as PS
        first = next(iter(first_teams(session, season)), None)
        D._event(session, season, 'fd_countdown_last', '⏱ <b>1 minute to go</b>'
                 + (f'\n{escape(first.name)} {PS.owner_tags(session, first)}, you pick first.' if first else ''))


# ── Calling the owners in private ────────────────────────────────────

def _call_text(session, season, team, place, left):
    from services import franchise_draft_preseason as PS
    minutes = max(1, round(left.total_seconds() / 60))
    kept = int(team.retained_count or 0)
    row = waiting(session, season)
    lines = [f'🏏 <b>The draft starts in {_span(minutes)}</b>', f'{escape(season.name)} · {PS.ist(datetime.fromisoformat(row["at"]))} IST', '',
             f'<b>{escape(team.name)}</b>',
             (f'• You pick {_place(place)} in round 1' if place else '• Your squad is already full'),
             f'• {D._money(season, team.purse_remaining_lakh)} to spend',
             f'• {kept} {"player" if kept == 1 else "players"} retained', '',
             'Open the Draft Room, look at the pool and fill your pick list. If your time runs out, the bot signs from that list.']
    return '\n'.join(lines)


def _place(n):
    return f'{n}{"th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")}'


def calls(session, season, *, main, now=None):
    """``[(claim key, tried key, telegram id, text)]`` still to be sent by this bot.

    Both bots share the claim, so a person is called once. A bot that could not
    deliver notes that it has tried and gives the claim back to the other one.
    """
    from models import FranchiseDraftAlert
    now, row = now or datetime.utcnow(), waiting(session, season)
    if row is None:
        return []
    left = datetime.fromisoformat(row['at']) - now
    if left < timedelta(seconds=15) or not main and now - datetime.fromisoformat(row['since']) < MAIN_BOT_FIRST:
        return []
    known = {key for key, in session.query(FranchiseDraftAlert.key).filter(
        FranchiseDraftAlert.season_id == season.id, FranchiseDraftAlert.key.like('go:%'))}
    order = {team.id: n for n, team in enumerate(first_teams(session, season), 1)}
    found, seen = [], set()
    for team in A.franchises(session, season.id):
        for tg_id in D.owner_ids(team):
            claim = f'go:{row["at"]}:{tg_id}'
            tried = claim + (':m' if main else ':f')
            if tg_id > 0 and tg_id not in seen and not {claim, tried} & known:
                seen.add(tg_id)
                found.append((claim, tried, tg_id, _call_text(session, season, team, order.get(team.id), left)))
    return found


def _mark(session, season_id, key):
    """True for the one caller that wrote this note first."""
    from sqlalchemy.exc import IntegrityError
    from models import FranchiseDraftAlert
    try:
        session.add(FranchiseDraftAlert(season_id=season_id, key=key))
        session.commit()
        return True
    except IntegrityError:
        session.rollback()
        return False


def _release(session, season_id, key):
    from models import FranchiseDraftAlert
    session.query(FranchiseDraftAlert).filter_by(season_id=season_id, key=key).delete(synchronize_session=False)
    session.commit()


async def send_calls(bot, session, season, *, now=None):
    """The franchise bot's part: whoever the main bot did not reach."""
    from telegram.error import RetryAfter
    from services import franchise_draft_alerts as alerts
    now, sent = now or datetime.utcnow(), 0
    if alerts._wait_until.get(season.id, now) > now:
        return 0
    for claim, tried, tg_id, text in calls(session, season, main=False, now=now):
        if not _mark(session, season.id, claim):
            continue
        try:
            reached = await alerts._try(bot.send_message(chat_id=tg_id, text=text, parse_mode='HTML', reply_markup=_buttons(season)))
        except RetryAfter as exc:
            _release(session, season.id, claim)
            alerts._wait_until[season.id] = alerts._pause(exc, max(now, datetime.utcnow()))
            break
        if not reached:
            _mark(session, season.id, tried)
            _release(session, season.id, claim)
        sent += bool(reached)
    return sent


def _buttons(season):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from services.miniapp_buttons import draft_room_button
    room, chat = draft_room_button(season.id, is_private=True), str(season.chat_id or '')
    rows = [[room]] if room else []
    if chat.startswith('-100'):
        rows.append([InlineKeyboardButton('💬 Open the draft group', url=f'https://t.me/c/{chat[4:]}/{season.board_message_id or 1}')])
    return InlineKeyboardMarkup(rows) if rows else None


# ── The main bot ─────────────────────────────────────────────────────

def _main_plan(now):
    """Everything the main bot should send now: ``(season id, claim, tried, person, text, buttons)``.

    Besides the call for the start, it passes on the private draft alerts of
    people who have not started the franchise bot.
    """
    from database import get_session
    from models import AuctionSeason, FranchiseBotReach, FranchiseDraft, FranchiseDraftAlert
    from services import franchise_draft_alerts as alerts
    session, plan = get_session(), []
    try:
        rows = (session.query(AuctionSeason).join(FranchiseDraft, FranchiseDraft.season_id == AuctionSeason.id)
                .filter(AuctionSeason.chat_id.isnot(None), AuctionSeason.status.in_((A.STATUS_SETUP, A.STATUS_LIVE))).all())
        for season in rows:
            markup = _buttons(season)
            plan += [(season.id, *call, markup) for call in calls(session, season, main=True, now=now)]
            shut = {tg_id for tg_id, in session.query(FranchiseBotReach.tg_id).filter(FranchiseBotReach.ok.is_(False))}
            if not shut:
                continue
            for keys, team, text in alerts.due(session, season, now):
                people = [tg_id for tg_id in D.owner_ids(team) if tg_id in shut]
                if not people:
                    continue
                mine = {tg_id: f'{keys[0]}:m{tg_id}' for tg_id in people}
                known = {key for key, in session.query(FranchiseDraftAlert.key).filter(
                    FranchiseDraftAlert.season_id == season.id, FranchiseDraftAlert.key.in_([keys[0], *mine.values()]))}
                # The franchise bot goes first; its note says that it has tried.
                if keys[0] in known:
                    plan += [(season.id, key, None, tg_id, text, markup) for tg_id, key in mine.items() if key not in known]
    finally:
        session.close()
    return plan


def _main_note(work, season_id, key):
    from database import get_session
    session = get_session()
    try:
        return work(session, season_id, key)
    finally:
        session.close()


async def main_bot_job(context):
    """Runs in the main bot. Never raises: a private message is only a courtesy."""
    from telegram.error import RetryAfter
    from services import franchise_draft_alerts as alerts
    global _main_waits
    now = datetime.utcnow()
    if _main_waits and _main_waits > now:
        return
    try:
        for season_id, claim, tried, tg_id, text, markup in await asyncio.to_thread(_main_plan, now):
            if not await asyncio.to_thread(_main_note, _mark, season_id, claim):
                continue
            try:
                reached = await alerts._try(context.bot.send_message(chat_id=tg_id, text=text, parse_mode='HTML', reply_markup=markup))
            except RetryAfter as exc:
                await asyncio.to_thread(_main_note, _release, season_id, claim)
                _main_waits = alerts._pause(exc, datetime.utcnow())
                break
            # A turn alert has no second sender, and after a timeout it may have
            # arrived: it keeps its claim. A call goes to the other bot.
            if not reached and tried:
                await asyncio.to_thread(_main_note, _mark, season_id, tried)
                await asyncio.to_thread(_main_note, _release, season_id, claim)
    except Exception as exc:
        logger.warning('draft messages from the main bot failed (%s)', type(exc).__name__)
