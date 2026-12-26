"""Force start: Trade & Retain closes, owners are called, and the draft starts by itself."""
import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import room  # noqa: F401
from test_draft_turn_alerts import Bot, PARTNER
from test_draft_channel_graphics import channel  # noqa: F401
from services import franchise_draft_alerts as alerts, franchise_draft_launch as L, franchise_draft_preseason as PS, franchise_draft_web as W


def ask(room, kind, accept=True, **values):
    shown = W.perform(room.db, room.season, ADMIN, dict(action='draft_preview', operation=kind, values=values))
    room.db.commit()
    if accept:
        answer(room, shown)
    return shown['confirmation']


def answer(room, shown):
    W.perform(room.db, room.season, ADMIN, dict(action='draft_answer', token=shown['confirmation']['token'] if 'confirmation' in shown else shown['token'], accept=True))
    room.db.commit()
    room.db.expire_all()


def said(room, kind):
    from models import AuctionEvent
    return [json.loads(e.detail_json) for e in room.db.query(AuctionEvent).filter_by(season_id=room.season.id, kind=kind).order_by(AuctionEvent.id)]


def tick(room, seconds):
    room.D.resolve_timeout(room.db, room.season, now=datetime.utcnow() + timedelta(seconds=seconds))
    room.db.commit()
    room.db.expire_all()


def test_it_closes_the_window_counts_down_and_starts(room):  # noqa: F811
    offer = PS.offer(room.db, room.season, OWNER, room.one.id, room.two.id, room.lots['Ben Archer'].id, room.lots['Eli Wood'].id)
    html = ask(room, 'forcestart', minutes='5')['html']
    assert 'Trade &amp; Retain closes at once' in html and '2 teams have not retained anyone' in html and '5 minutes' in html
    assert not PS.active(room.db, room.season) and offer.status == 'cancelled' and room.season.status == 'setup'
    calls = said(room, 'fd_countdown')
    assert len(calls) == 1 and 'starts in 5 minutes' in calls[0]['html'] and 'Trade &amp; Retain is closed' in calls[0]['html']
    assert all(f'tg://user?id={who}' in calls[0]['html'] for who in (OWNER, OTHER))
    assert said(room, 'fd_preseason_closed')[0]['silent']           # one message says both
    state = room.post()[1]['state']
    assert 290 < (datetime.fromisoformat(state['starts_at'][:-1]) - datetime.utcnow()).total_seconds() <= 300
    tick(room, 200)
    assert room.season.status == 'setup' and not said(room, 'fd_countdown_last')
    for _ in range(2):
        tick(room, 245)
    assert len(said(room, 'fd_countdown_last')) == 1
    tick(room, 301)
    assert room.season.status == 'live' and L.waiting(room.db, room.season) is None and len(said(room, 'fd_started')) == 1
    assert room.post()[1]['state']['starts_at'] is None and room.post()[1]['state']['deadline']


def test_retaining_while_the_admin_reads_the_preview_does_not_block_it(room):  # noqa: F811
    shown = ask(room, 'forcestart', accept=False, minutes='10')
    PS.retain(room.db, room.season, room.one, room.lots['Asha Root'], actor=OWNER)
    room.db.commit()
    answer(room, shown)
    assert L.waiting(room.db, room.season)['minutes'] == 10


def test_a_draft_that_cannot_start_changes_nothing(room):  # noqa: F811
    room.two.owner_tg_id = None
    room.db.commit()
    with pytest.raises(room.A.AuctionError, match='nothing was changed(.|\n)*Prayagraj Archers: assign a valid owner'):
        L.begin(room.db, room.season, 5, by_tg_id=ADMIN)
    room.db.rollback()
    assert PS.active(room.db, room.season) and L.waiting(room.db, room.season) is None


def test_something_breaks_during_the_countdown(room):  # noqa: F811
    L.begin(room.db, room.season, 5, by_tg_id=ADMIN)
    room.two.owner_tg_id = None
    room.db.commit()
    tick(room, 301)
    assert room.season.status == 'setup' and L.waiting(room.db, room.season) is None
    assert 'could not start' in said(room, 'fd_countdown_stopped')[0]['html']
    tick(room, 303)
    assert len(said(room, 'fd_countdown_stopped')) == 1


def test_now_stop_change_and_the_ordinary_start(room):  # noqa: F811
    with pytest.raises(room.A.AuctionError, match='Only Draft Admins'):
        L.begin(room.db, room.season, 5, by_tg_id=OWNER)
    for wrong in ('61', '-1', 'soon', '', '٥'):
        with pytest.raises(room.A.AuctionError, match='1 to 60'):
            L.begin(room.db, room.season, wrong, by_tg_id=ADMIN)
    ask(room, 'forcestart', minutes=5)
    with pytest.raises(room.A.AuctionError, match='Stop the countdown first'):
        PS.set_deadline(room.db, room.season, datetime.utcnow() + timedelta(days=1), actor=ADMIN)
    ask(room, 'forcestart', minutes=10)
    assert L.waiting(room.db, room.season)['minutes'] == 10 and 'New countdown' in said(room, 'fd_countdown')[1]['html']
    ask(room, 'forcestop')
    tick(room, 700)
    assert room.season.status == 'setup' and not PS.active(room.db, room.season)
    PS.set_deadline(room.db, room.season, datetime.utcnow() + timedelta(days=1), actor=ADMIN)      # and it can open again
    ask(room, 'forcestart', minutes='now')
    assert room.season.status == 'live'
    with pytest.raises(room.A.AuctionError, match='already started'):
        L.begin(room.db, room.season, 5, by_tg_id=ADMIN)


def test_start_during_the_countdown_starts_at_once(room):  # noqa: F811
    L.begin(room.db, room.season, 10, by_tg_id=ADMIN)
    room.D.start(room.db, room.season, by_tg_id=ADMIN)
    room.db.commit()
    assert room.season.status == 'live' and L.waiting(room.db, room.season) is None


def test_the_telegram_command(room):  # noqa: F811
    from handlers import franchise_draft as H
    send = lambda command, raw='': H.execute(room.db, ADMIN, room.season.chat_id, room.season.id, command, raw)
    press = lambda packet, words: H.execute_callback(room.db, ADMIN, room.season.chat_id, room.season.id, next(
        b.callback_data for row in packet['markup'].inline_keyboard for b in row if words in b.text))
    shown = press(send('dforcestart'), '5 minutes')
    assert 'Force start the draft?' in shown['text']
    press(shown, 'Yes, start it')
    room.db.commit()
    board = send('draft')
    assert 'The draft starts at' in board['text'] and any('Force start' in b.text for row in board['markup'].inline_keyboard for b in row)
    assert 'stopped' in press(send('dforce'), 'Stop the countdown')['text']
    assert L.waiting(room.db, room.season) is None
    with pytest.raises(room.A.AuctionError, match='Only Draft Admins'):
        H.execute(room.db, OWNER, room.season.chat_id, room.season.id, 'dforcestart', '5')


# ── Private calls ────────────────────────────────────────────────────

@pytest.fixture
def bots(room, monkeypatch):  # noqa: F811
    from sqlalchemy.orm import sessionmaker
    monkeypatch.setattr('database.get_session', sessionmaker(bind=room.db.get_bind(), autoflush=False))
    alerts._wait_until.clear()
    room.A.set_co_owners(room.db, room.one, [PARTNER])
    room.db.commit()

    def main(bot):
        asyncio.run(L.main_bot_job(SimpleNamespace(bot=bot)))
        return sorted(bot.take())

    def franchise(bot, seconds):
        room.db.expire_all()
        asyncio.run(L.send_calls(bot, room.db, room.season, now=datetime.utcnow() + timedelta(seconds=seconds)))
        return sorted(bot.take())
    return SimpleNamespace(main=main, franchise=franchise)


def test_the_main_bot_calls_first_and_the_franchise_bot_covers_the_rest(room, bots):  # noqa: F811
    L.begin(room.db, room.season, 5, by_tg_id=ADMIN)
    room.db.commit()
    everyone = Bot(OWNER, OTHER, PARTNER)
    assert bots.franchise(everyone, 5) == []                        # the main bot goes first
    title = 'The draft starts in 5 minutes'
    assert bots.main(Bot(OWNER, OTHER)) == [(OWNER, title), (OTHER, title)]
    assert bots.main(Bot(OWNER, OTHER)) == []
    assert bots.franchise(everyone, 40) == [(PARTNER, 'The draft starts in 4 minutes')]
    assert bots.franchise(everyone, 50) == []
    L.stop(room.db, room.season, by_tg_id=ADMIN)
    L.begin(room.db, room.season, 10, by_tg_id=ADMIN)
    room.db.commit()
    assert len(bots.main(everyone)) == 3                            # a new countdown calls again


def test_a_call_is_never_lost_or_doubled_when_telegram_is_slow(room, bots, monkeypatch):  # noqa: F811
    from telegram.error import RetryAfter, TimedOut
    monkeypatch.setattr(L, '_main_waits', None)
    L.begin(room.db, room.season, 5, by_tg_id=ADMIN)
    room.db.commit()
    busy = Bot(OWNER, OTHER, PARTNER)
    busy.error = RetryAfter(20)
    assert bots.main(busy) == [] and L._main_waits > datetime.utcnow()
    busy.error = None
    assert bots.main(busy) == []                                    # Telegram asked for a break
    monkeypatch.setattr(L, '_main_waits', None)

    class Slow(Bot):
        """While this bot is busy with the first owner, the other bot takes over."""
        async def send_message(self, chat_id, text, **kwargs):
            if not self.sent and not self.error:
                self.error = TimedOut()
                others.append(await L.send_calls(second, room.db, room.season, now=datetime.utcnow() + timedelta(seconds=40)))
            await super().send_message(chat_id, text, **kwargs)
    second, others = Bot(OWNER, OTHER, PARTNER), []
    assert bots.main(Slow(OWNER, OTHER, PARTNER)) == []
    late = bots.franchise(second, 60)
    assert others == [2] and sorted(who for who, _ in late) == sorted([OWNER, OTHER, PARTNER])
    assert bots.main(busy) == [] and bots.franchise(second, 70) == []


def test_the_last_minute_call_also_comes_in_a_two_minute_countdown(room):  # noqa: F811
    L.begin(room.db, room.season, 2, by_tg_id=ADMIN)
    room.db.commit()
    tick(room, 30)
    assert not said(room, 'fd_countdown_last')
    tick(room, 65)
    assert len(said(room, 'fd_countdown_last')) == 1


def test_the_main_bot_passes_on_alerts_the_franchise_bot_cannot_deliver(room, bots):  # noqa: F811
    PS.close(room.db, room.season, actor=ADMIN)
    room.D.set_order(room.db, room.season, [room.one.id, room.two.id])
    room.D.start(room.db, room.season)
    room.db.commit()
    everyone = Bot(OWNER, OTHER, PARTNER)
    assert bots.main(everyone) == []                                # not its turn to speak yet
    asyncio.run(alerts.send_due(Bot(PARTNER, OTHER), room.db, room.season))
    assert bots.main(everyone) == [(OWNER, 'Your turn to pick')]
    assert bots.main(everyone) == []


def test_the_channel_gets_the_retention_cards_during_the_countdown(channel):  # noqa: F811
    PS.retain(channel.db, channel.season, channel.one, channel.lots['Asha Root'], actor=OWNER)
    PS.retain(channel.db, channel.season, channel.two, channel.lots['Dev Curran'], actor=OTHER)
    L.begin(channel.db, channel.season, 5, by_tg_id=ADMIN)
    assert channel.look() == [['Retained players'], ['Kochi Tuskers: retained players', 'Prayagraj Archers: retained players']]
    assert channel.look() == []
    L.stop(channel.db, channel.season, by_tg_id=ADMIN)
    PS.set_deadline(channel.db, channel.season, datetime.utcnow() + timedelta(days=1), actor=ADMIN)
    PS.release(channel.db, channel.season, channel.two, channel.lots['Dev Curran'], actor=OTHER)
    assert channel.look() == []
    L.begin(channel.db, channel.season, 5, by_tg_id=ADMIN)
    assert channel.look() == [['Retained players'], ['Kochi Tuskers: retained players']]
