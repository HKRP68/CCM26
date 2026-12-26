"""Private "you're next", "your turn" and "2 minutes left" messages."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest, Forbidden, RetryAfter, TimedOut
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import room  # noqa: F401
from services import franchise_draft_alerts as alerts, franchise_draft_preseason as PS

PARTNER = 981777


class Bot:
    """Only these people have started the bot."""
    def __init__(self, *started):
        self.started, self.sent, self.typed, self.error = set(started), [], [], None

    async def _go(self, chat_id):
        if self.error:
            raise self.error
        if chat_id not in self.started:
            raise Forbidden("bot can't initiate conversation with a user")

    async def send_message(self, chat_id, text, **kwargs):
        await self._go(chat_id)
        self.sent.append((chat_id, text.split('</b>')[0].split('<b>')[1]))

    async def send_chat_action(self, chat_id, action):
        self.typed.append(chat_id)
        await self._go(chat_id)

    def take(self):
        rows, self.sent = self.sent, []
        return rows


@pytest.fixture
def live(room):
    alerts._wait_until.clear()
    now = datetime.utcnow()
    PS.close(room.db, room.season, actor=ADMIN)
    room.A.set_co_owners(room.db, room.one, [PARTNER])
    room.D.set_order(room.db, room.season, [room.one.id, room.two.id])
    room.D.configure_clock(room.db, room.season, 600, now=now)
    room.D.start(room.db, room.season, now=now)
    room.db.commit()
    room.now = now
    return room


def tick(room, bot, seconds=0):
    return asyncio.run(alerts.send_due(bot, room.db, room.season, now=room.now + timedelta(seconds=seconds)))


def test_each_alert_goes_once_to_owner_and_co_owner(live):
    bot = Bot(OWNER, OTHER, PARTNER)
    tick(live, bot)
    assert sorted(bot.take()) == [(OWNER, 'Your turn to pick'), (OTHER, 'You’re next'), (PARTNER, 'Your turn to pick')]
    tick(live, bot, 2)
    tick(live, bot, 470)
    assert bot.take() == []
    tick(live, bot, 481)
    assert sorted(bot.take()) == [(OWNER, '2 minutes left'), (PARTNER, '2 minutes left')]
    tick(live, bot, 483)
    assert bot.take() == []
    live.D.resolve_timeout(live.db, live.season, now=live.now + timedelta(seconds=601))
    live.db.commit()
    tick(live, bot, 602)
    # Round 2 starts with the same team, so nobody is told "you're next" twice.
    assert (OTHER, 'Your turn to pick') in bot.take()


def test_a_restart_repeats_nothing_and_an_undo_calls_the_team_again(live):
    bot = Bot(OWNER, OTHER)
    tick(live, bot)
    bot.take()
    alerts._wait_until.clear()
    live.db.expire_all()
    tick(live, Bot(OWNER, OTHER), 5)
    live.D.skip_turn(live.db, live.season, OWNER, now=live.now + timedelta(seconds=9))
    tick(live, bot, 10)
    assert (OTHER, 'Your turn to pick') in bot.take()
    live.D.pause(live.db, live.season)
    tick(live, bot, 11)
    assert bot.take() == []                       # nobody is called while paused
    live.D.undo_last(live.db, live.season)
    live.D.start(live.db, live.season, resume_only=True, now=live.now + timedelta(seconds=20))
    live.db.commit()
    tick(live, bot, 21)
    assert (OWNER, 'Your turn to pick') in bot.take()


@pytest.mark.parametrize('seconds, texts', [(0, ['Your turn to pick']), (60, ['Your turn to pick']), (240, ['Your turn to pick', '2 minutes left'])])
def test_last_call_needs_a_timer_that_is_long_enough(live, seconds, texts):
    live.D.configure_clock(live.db, live.season, seconds, now=live.now)
    live.db.commit()
    bot = Bot(OWNER)
    for at in range(0, 236, 5):
        if not seconds or at < seconds - 5:
            tick(live, bot, at)
    assert [text for _who, text in bot.take()] == texts


def test_people_who_never_started_the_bot_are_skipped_and_listed(live):
    bot = Bot(PARTNER)
    assert tick(live, bot) == 1 and bot.take() == [(PARTNER, 'Your turn to pick')]
    assert [t.name for t in alerts.unreachable_teams(live.db, live.season)] == ['Prayagraj Archers']
    assert live.post()[1]['alerts']['on'] is False
    asyncio.run(alerts.check_reach(bot, live.db, live.season, now=live.now))
    assert bot.typed == []                        # asked a moment ago
    bot.started.add(OWNER)
    later = live.now + timedelta(minutes=6)
    version = live.post()[1]['version']
    asyncio.run(alerts.check_reach(bot, live.db, live.season, now=later))
    assert bot.typed == [OWNER, OTHER] and bot.sent == []
    assert live.post()[1]['alerts']['on'] is True and live.post()[1]['version'] != version


def test_telegram_trouble_never_stops_the_draft_clock(live, monkeypatch):
    from services import franchise_draft_delivery as DD

    async def nothing(*_a, **_k):
        return 0
    for name in ('drain_events', 'refresh_board', 'warn_if_deaf'):
        monkeypatch.setattr(DD, name, nothing)
    for error in (TimedOut(), BadRequest('Chat not found'), RetryAfter(30), RuntimeError('boom')):
        bot = Bot(OWNER, OTHER)
        bot.error = error
        live.D.configure_clock(live.db, live.season, 600)
        asyncio.run(DD.tick(bot, live.db, live.season))
    draft = live.D.get_draft(live.db, live.season)
    draft.pick_deadline_at = datetime.utcnow() - timedelta(seconds=1)
    live.db.commit()
    asyncio.run(DD.tick(bot, live.db, live.season))
    assert live.D.turn(live.db, live.season).id == live.two.id


def test_closing_reminder_also_reaches_owners_in_private(room):
    alerts._wait_until.clear()
    now = datetime.utcnow()
    PS.set_deadline(room.db, room.season, now + timedelta(days=2), now=now)
    PS.retain(room.db, room.season, room.one, room.lots['Asha Root'], actor=OWNER)
    room.now = now + timedelta(hours=25)
    PS.settle(room.db, room.season, room.now)
    room.db.commit()
    bot = Bot(OWNER, OTHER)
    tick(room, bot)
    tick(room, bot, 60)
    assert bot.take() == [(OTHER, 'Trade &amp; Retain closes in 23 hours')]
    tick(room, bot, 3600)
    assert bot.take() == []


def test_the_organiser_sees_which_teams_get_no_alerts(live):
    from services import franchise_draft_web as W
    tick(live, Bot(OWNER))
    shown = W.payload(live.db, live.season, {}, dict(part='teams'), actor=ADMIN)
    assert shown['no_alerts'] == ['Prayagraj Archers']
