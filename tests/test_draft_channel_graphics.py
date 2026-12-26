"""Draft graphics Stats HQ posts in the main channel."""
import asyncio
import io
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image
from telegram.error import Forbidden, TimedOut
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import room  # noqa: F401
import database
import stats_bot
from services import franchise_draft_admin as M, franchise_draft_autofill as F, franchise_draft_preseason as PS
from services.stats_hub import draft_posts as P

CHAT = '@main_channel'


class Channel:
    def __init__(self):
        self.sent, self.trouble = [], None

    def _take(self, items):
        if self.trouble:
            raise self.trouble
        for picture, words in items:
            assert Image.open(picture).width == 1280
        self.sent.append([words.split('</b>')[0].split('<b>')[1] for _picture, words in items])
        return [SimpleNamespace(message_id=len(self.sent) * 100 + n) for n in range(len(items))]

    async def send_photo(self, chat, photo, caption=None, parse_mode=None):
        assert chat == CHAT and parse_mode == 'HTML'
        return self._take([(photo, caption)])[0]

    async def send_media_group(self, chat, media):
        assert chat == CHAT
        return self._take([(io.BytesIO(m.media.input_file_content), m.caption) for m in media])

    def take(self):
        rows, self.sent = self.sent, []
        return rows


@pytest.fixture
def channel(room, monkeypatch):
    from sqlalchemy.orm import sessionmaker
    engine = room.db.get_bind()
    factory = stats_bot.read_only(sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setattr(database, 'engine', engine)
    monkeypatch.setattr(database, 'get_session', factory)
    bot, time = Channel(), SimpleNamespace(clock=0.0, later=timedelta())

    def desk():
        return P.DraftDesk([CHAT], clock=lambda: time.clock, now=lambda: datetime.utcnow() + time.later)
    room.desk = desk()

    def look(seconds=60, which=None):
        """What reaches the channel ``seconds`` from now."""
        room.db.commit()
        time.later = timedelta(seconds=seconds)
        time.clock += 1000
        asyncio.run((which or room.desk).look(SimpleNamespace(bot=bot)))
        return bot.take()

    def pick(name, user):
        room.D.confirm_pick(room.db, room.season, room.D.preview_pick(room.db, room.season, user, name).token, user)
    room.bot, room.look, room.pick, room.new_desk = bot, look, pick, desk
    return room


def start(room):
    PS.close(room.db, room.season, actor=ADMIN)
    room.D.set_order(room.db, room.season, [room.one.id, room.two.id])
    room.D.start(room.db, room.season)


def test_a_whole_draft_in_the_channel(channel):
    offer = PS.offer(channel.db, channel.season, OWNER, channel.one.id, channel.two.id, channel.lots['Ben Archer'].id, channel.lots['Eli Wood'].id)
    PS.answer_trade(channel.db, channel.season, OTHER, offer.token, True)
    PS.retain(channel.db, channel.season, channel.one, channel.lots['Asha Root'], actor=OWNER)
    assert channel.look() == [['Trade']]                          # retentions wait until the window closes
    start(channel)
    assert channel.look(20) == []                                 # time to undo a slip
    assert channel.look() == [['Retained players'], ['Kochi Tuskers: retained players'], ['The draft is on!']]
    channel.pick('Cara Buttler', OWNER)
    assert channel.look() == []
    channel.pick('Ben Archer', OTHER)
    assert channel.look() == [['Round 1 complete']]
    assert channel.look() == [] and channel.look(which=channel.new_desk()) == []      # nor after a restart
    channel.D.skip_turn(channel.db, channel.season, OTHER)
    channel.pick('Dev Curran', OWNER)                             # that fills the first squad
    assert channel.look() == [['Round 2 complete'], ['Kochi Tuskers: squad complete']]
    channel.pick('Eli Wood', OTHER)
    channel.pick('Fay Ali', OTHER)
    assert channel.season.status == 'completed'
    assert channel.look() == [['Round 3 complete'], ['Skipped picks complete'], ['Prayagraj Archers: squad complete'], ['The draft is complete']]
    assert channel.look() == []


def test_an_undone_pick_is_not_posted_and_a_corrected_round_is_posted_again(channel):
    start(channel)
    channel.pick('Cara Buttler', OWNER)
    channel.pick('Ben Archer', OTHER)
    channel.D.pause(channel.db, channel.season)
    channel.D.undo_last(channel.db, channel.season)
    assert channel.look() == [['The draft is on!']]
    channel.D.start(channel.db, channel.season, resume_only=True)
    channel.pick('Eli Wood', OTHER)
    assert channel.look() == [['Round 1 complete']]
    channel.D.pause(channel.db, channel.season)
    channel.D.undo_last(channel.db, channel.season)
    channel.D.start(channel.db, channel.season, resume_only=True)
    channel.pick('Asha Root', OTHER)
    assert channel.look() == [['Round 1 complete']]


def test_auto_draft_sends_the_squads_together_and_no_flood_of_rounds(channel):
    start(channel)
    F.apply(channel.db, channel.season, ADMIN, F.plan(channel.db, channel.season))
    assert channel.look() == [['The draft is on!'], ['Kochi Tuskers: squad complete', 'Prayagraj Archers: squad complete'], ['The draft is complete']]


def test_the_figures_in_the_words(channel):
    start(channel)
    channel.pick('Asha Root', OWNER)
    channel.pick('Hal Jacks', OTHER)
    channel.db.commit()
    book = P.Book(channel.db, channel.season)
    post = next(p for p in P.due(book) if p.key.startswith('round:1:'))
    words = post.make()[1]
    assert '2 signings for ₹29 Cr' in words and 'Biggest buy: <b>Asha Root</b> to Kochi Tuskers, ₹20 Cr' in words
    assert P.cr(2150) == '21.5 CR' and P.cr(5) == '0.05 CR' and P.cr(0) == '0 CR'
    channel.lots['Hal Jacks'].name = 'A <b> & Co'
    assert '&lt;b&gt; &amp; Co' in P._squad(book, channel.two)[1]


def test_trouble_is_tried_again_and_a_slow_answer_is_not(channel):
    start(channel)
    channel.bot.trouble = Forbidden('bot is not a member of the channel chat')
    assert channel.look() == []
    channel.db.expire_all()
    from models import FranchiseDraftPost as Note
    note = channel.db.query(Note).one()
    assert note.status == P.FAILED and 'not a member' in note.last_error
    channel.bot.trouble = None
    assert channel.look() == [['The draft is on!']]
    channel.pick('Asha Root', OWNER)
    channel.pick('Hal Jacks', OTHER)
    channel.bot.trouble = TimedOut()
    channel.look()
    channel.bot.trouble = None
    assert channel.look() == []


def test_switched_off_unbound_and_old_drafts_stay_out(channel):
    row = M.prepare(channel.db, channel.season, ADMIN, 'channelgraphics', {'posting': 'off'})
    M.answer(channel.db, channel.season, ADMIN, row.token, accept=True)
    start(channel)
    assert channel.look() == []
    row = M.prepare(channel.db, channel.season, ADMIN, 'channelgraphics', {'posting': 'on'})
    M.answer(channel.db, channel.season, ADMIN, row.token, accept=True)
    chat, channel.season.chat_id = channel.season.chat_id, None
    assert channel.look() == []
    channel.season.chat_id = chat
    assert channel.look(4 * 3600) == []                           # woke up too late
    assert channel.look(which=channel.new_desk()) == [['The draft is on!']]


def test_a_database_without_the_new_table_only_logs(channel, caplog):
    from models import FranchiseDraftPost
    start(channel)
    channel.db.commit()
    FranchiseDraftPost.__table__.drop(channel.db.get_bind())
    assert channel.look() == [] and channel.look() == []


def test_the_mark_is_only_for_season_seven():
    assert P._is_seven('CMU Season 7') and P._is_seven('S7 Draft') and P._is_seven('Mega Draft')
    assert not P._is_seven('CMU Season 8') and not P._is_seven('CMU S17')


def test_where_it_posts():
    base = dict(STATS_BOT_TOKEN='123456:' + 'a' * 30, DATABASE_URL='sqlite:///x.db')
    read = lambda value=None: stats_bot.load_settings({**base, **({'STATS_DRAFT_CHAT': value} if value is not None else {})}).draft_chats
    assert read() == read('') == ('@cricmasterultra',)
    assert read('off') == () and read('@first, -1001234567890') == ('@first', '-1001234567890')
    with pytest.raises(ValueError, match='STATS_DRAFT_CHAT'):
        read('group')


def test_a_draft_the_organiser_ends_late_still_gets_its_last_posts(channel):
    from models import AuctionEvent, FranchiseDraftPick
    channel.D.configure_rounds(channel.db, channel.season, 3, min_squad_size=1)
    start(channel)
    channel.pick('Cara Buttler', OWNER)
    channel.pick('Ben Archer', OTHER)
    channel.pick('Asha Root', OTHER)
    early = datetime.utcnow() - timedelta(hours=5)
    for row in [*channel.db.query(AuctionEvent), *channel.db.query(FranchiseDraftPick)]:
        row.created_at = early
    channel.D.pause(channel.db, channel.season)
    row = M.prepare(channel.db, channel.season, ADMIN, 'finish', {})
    M.answer(channel.db, channel.season, ADMIN, row.token, accept=True)
    assert channel.season.status == 'completed'
    sent = channel.look()
    assert ['Round 2 complete'] in sent and sent[-1] == ['The draft is complete']
    assert sorted(sum(sent, []))[:2] == ['Kochi Tuskers: squad complete', 'Prayagraj Archers: squad complete']
