"""Asking Stats HQ for the retention graphics, and hearing why they did not appear."""
from datetime import datetime, timedelta

import httpx
import pytest
from telegram.error import Forbidden, TimedOut
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import room  # noqa: F401
from test_draft_channel_graphics import channel  # noqa: F401
from handlers import franchise_draft as H
from services import franchise_draft_graphics as G, franchise_draft_preseason as PS, franchise_draft_web as W

CARDS = [['Retained players'], ['Kochi Tuskers: retained players', 'Prayagraj Archers: retained players']]


@pytest.fixture
def kept(channel):  # noqa: F811
    PS.retain(channel.db, channel.season, channel.one, channel.lots['Asha Root'], actor=OWNER)
    PS.retain(channel.db, channel.season, channel.two, channel.lots['Dev Curran'], actor=OTHER)
    channel.db.commit()

    def ask():
        from models import AuctionEvent
        W.perform(channel.db, channel.season, ADMIN, dict(action='draft_retention_post'))
        channel.db.commit()
        return channel.db.query(AuctionEvent).filter_by(kind=G.ASKED).order_by(AuctionEvent.id.desc()).first()
    channel.ask = ask
    channel.state = lambda **later: G.status(channel.db, channel.season, datetime.utcnow() + timedelta(**later))
    return channel


def older(channel, event, **ago):
    event.created_at -= timedelta(**ago)
    channel.db.commit()


def closed(channel):
    from models import AuctionEvent
    PS.close(channel.db, channel.season, actor=ADMIN)
    channel.db.commit()
    return channel.db.query(AuctionEvent).filter_by(kind='fd_preseason_closed').one()


def test_a_missed_post_can_be_asked_for_and_repeated(kept):
    older(kept, closed(kept), hours=20)
    assert kept.look() == [] and kept.state()['state'] == 'missed'
    first = kept.ask()
    assert kept.state()['state'] == 'sending'
    assert kept.look(5) == CARDS and kept.look() == []              # at once, and once
    assert kept.state()['text'] == 'Posted: 3 pictures in the main channel.'
    with pytest.raises(kept.A.AuctionError, match='Asked a moment ago'):
        kept.ask()
    kept.db.rollback()
    older(kept, first, minutes=5)
    kept.ask()
    assert kept.look(5) == CARDS


def test_it_works_while_the_window_is_open_and_the_closing_still_posts(kept):
    assert kept.look() == [] and kept.state()['state'] == 'open'
    kept.ask()
    assert kept.look(5) == CARDS
    closed(kept)
    assert kept.look() == CARDS


def test_the_ordinary_post_is_not_doubled_by_a_request(kept):
    closed(kept)
    kept.ask()
    assert kept.look() == CARDS and kept.look() == []


def test_the_reason_is_shown(kept):
    kept.ask()
    kept.bot.trouble = Forbidden('Forbidden: bot is not a member of the channel chat')
    kept.look(5)
    found = kept.state()
    assert found['state'] == 'failed' and 'Make it an admin' in found['text'] and 'keeps trying' in found['text']
    kept.bot.trouble = None
    assert kept.look() == CARDS and kept.state()['state'] == 'posted'


def test_a_stats_bot_that_does_not_answer(kept):
    kept.ask()
    assert kept.state(seconds=30)['state'] == 'sending'
    assert 'running and has the latest version' in kept.state(minutes=3)['text']


@pytest.mark.parametrize('cause, state, again', [(httpx.WriteTimeout('slow'), 'failed', CARDS), (httpx.ReadTimeout('slow'), 'unsure', [])])
def test_an_upload_that_broke_off_is_repeated_and_an_unconfirmed_one_is_mentioned(kept, cause, state, again):
    kept.ask()
    kept.bot.trouble = TimedOut()
    kept.bot.trouble.__cause__ = cause
    kept.look(5)
    assert kept.state()['state'] == state
    kept.bot.trouble = None
    assert kept.look() == again


def test_what_stands_in_the_way(kept):
    from services import franchise_draft_admin as M
    row = M.prepare(kept.db, kept.season, ADMIN, 'channelgraphics', {'posting': 'off'})
    M.answer(kept.db, kept.season, ADMIN, row.token, accept=True)
    kept.db.commit()
    assert 'Turn it on in Draft Settings' in kept.state()['text'] and not kept.state()['can_post']
    with pytest.raises(kept.A.AuctionError, match='Main Channel Graphics is Off'):
        kept.ask()


def test_only_draft_admins_ask_and_the_website_shows_the_state(kept):
    from services.auction_webapp import AccessError
    with pytest.raises((AccessError, kept.A.AuctionError)):
        W.perform(kept.db, kept.season, OWNER, dict(action='draft_retention_post'))
    page = lambda who: W.payload(kept.db, kept.season, dict(draft={}), dict(part='preseason'), actor=who)['preseason']
    assert page(ADMIN)['graphics']['state'] == 'open' and 'graphics' not in page(OWNER)


def test_the_telegram_command(kept):
    chat, sid = kept.season.chat_id, kept.season.id
    shown = H.execute(kept.db, ADMIN, chat, sid, 'dretained')
    button = next(b for row in shown['markup'].inline_keyboard for b in row if 'Post them now' in b.text)
    assert 'still open' in shown['text']
    assert 'is posting' in H.execute_callback(kept.db, ADMIN, chat, sid, button.callback_data)['text']
    assert kept.look(5) == CARDS
    assert 'Posted: 3 pictures' in H.execute(kept.db, ADMIN, chat, sid, 'dretained')['text']
    with pytest.raises(kept.A.AuctionError, match='Only Draft Admins'):
        H.execute(kept.db, OWNER, chat, sid, 'dretained', 'now')
