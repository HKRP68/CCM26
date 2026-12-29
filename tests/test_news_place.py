"""The channel a tournament's pictures and news go to."""
import asyncio
import os
import sys
from types import SimpleNamespace as N
from unittest.mock import AsyncMock

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pytest

import database
from handlers import tournament_admin as A
from services import news_place as P
from test_team_sheet import empty, world  # noqa: F401

HERE = -1001234567890


@pytest.mark.parametrize("typed, read", [("@cmuseason", "@cmuseason"), ("cmuseason", "@cmuseason"), (" https://t.me/cmuseason ", "@cmuseason"), ("t.me/cmuseason/55", "@cmuseason"),
                                         ("https://t.me/s/cmuseason", "@cmuseason"), ("https://t.me/c/1234567890/12", HERE), ("-1001234567890", HERE)])
def test_every_way_to_name_a_channel(typed, read):
    assert P.read(typed) == read


@pytest.mark.parametrize("typed", ["", "12345", "-55", "my channel", "https://t.me/+AbCdEf", "@ab"])
def test_what_is_no_channel(typed):
    with pytest.raises(ValueError):
        P.read(typed)


def telegram(kind="channel", may=True):
    asked = []

    def call(method, **body):
        asked.append((method, body))
        if method == "getChat":
            return dict(ok=True, result=dict(id=HERE, title="CMU News", type=kind))
        return dict(ok=may, description=None if may else "need administrator rights in the channel chat")
    call.asked = asked
    return call


def test_only_a_place_where_the_bot_has_posted():
    call = telegram()
    assert P.found(call, "@cmunews", "Cup <7>") == dict(id=HERE, title="CMU News", type="channel", username=None)
    assert call.asked[1][1]["chat_id"] == HERE and "Cup &lt;7&gt;" in call.asked[1][1]["text"]
    with pytest.raises(ValueError, match="administrator rights.*as an admin"):
        P.found(telegram(may=False), "@cmunews", "Cup")
    with pytest.raises(ValueError, match="as an admin"):
        P.found(lambda *a, **k: None, "@cmunews", "Cup")
    with pytest.raises(ValueError, match="a person"):
        P.found(telegram("private"), "@somebody", "Cup")


def test_posts_go_to_the_channel_and_the_group_stays_the_group(world):
    from services import match_days, tournament_intelligence as intel
    from datetime import datetime, timedelta
    db, tour = world.db, world.tour
    group = tour.announce_chat_id
    assert group and tour.news_chat == group
    P.use(db, tour, dict(id=HERE, title="CMU News", type="channel"))
    db.commit()
    assert tour.news_chat == HERE and tour.announce_chat_id == group and P.name(db, tour) == "CMU News"
    now = datetime.utcnow().replace(microsecond=0)
    match_days.configure(db, tour, now + timedelta(hours=1), now=now)
    day = match_days.days(db, tour)[0]
    assert match_days.opening_post(db, tour, day, now, picture=False).chat_id == HERE
    assert match_days.closing_post(db, tour, day, now, picture=False).chat_id == HERE
    assert intel.can_view(db, tour, 5, chat_id=group, group=True) and not intel.can_view(db, tour, 5, chat_id=HERE, group=True)
    tour.announce_chat_id = None        # a channel is enough
    assert tour.news_chat == HERE


@pytest.fixture
def command(world, monkeypatch):
    monkeypatch.setattr(A, "get_session", database.get_session)
    monkeypatch.setattr(A, "_require_admin", AsyncMock(return_value=True))
    said = AsyncMock()
    monkeypatch.setattr(A, "_reply", said)
    bot = N(get_chat=AsyncMock(return_value=N(id=HERE, title="CMU News", type="channel")), send_message=AsyncMock())

    def send(*args, chat=7):
        asyncio.run(A.tsetchat_handler(N(effective_chat=N(id=chat)), N(args=list(args), bot=bot)))
        world.db.expire_all()
        return said.await_args.args[1]
    world.send, world.bot = send, bot
    return world


def test_the_command_takes_a_channel(command):
    group = command.tour.announce_chat_id
    assert "/tsetchat @channelname" in command.send()
    assert "go to <b>CMU News</b> now" in command.send(f"#{command.tour.id}", "@cmunews")
    assert command.tour.news_chat == HERE and command.tour.announce_chat_id == group
    assert "still go to <b>CMU News</b>" in command.send(f"#{command.tour.id}", chat=-42)       # the group is set, the channel stays
    assert command.tour.announce_chat_id == -42 and command.tour.news_chat == HERE


def test_a_channel_where_the_bot_may_not_post_is_not_saved(command):
    from telegram.error import Forbidden
    command.bot.send_message.side_effect = Forbidden("bot is not a member of the channel chat")
    assert "as an admin" in command.send("@cmunews", f"#{command.tour.id}")
    assert command.tour.news_chat_id is None
