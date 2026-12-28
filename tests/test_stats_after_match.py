"""What Stats HQ posts by itself after a match, and what the main bot leaves to it."""
import asyncio
from datetime import datetime, timedelta
import io
import os
import sys
from types import SimpleNamespace

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pytest
from PIL import Image
from sqlalchemy.orm import sessionmaker
from telegram.error import Forbidden, TimedOut

import _stats_hub_world as stage
import database
import stats_bot
from models import Tournament, TournamentChannelPost as Note, TournamentMatch, TournamentPlayerStats
from services.s7 import season
from services.stats_hub import after_match as A, book, graphics

CHAT = "@a_channel"


class Telegram:
    """Keeps what is sent; ``trouble`` is raised instead when set."""
    username = "HQBot"

    def __init__(self):
        self.sent, self.trouble = [], None

    async def _take(self, kind, chat, pictures, words, quiet, markup=None):
        if self.trouble:
            raise self.trouble
        self.sent.append(SimpleNamespace(kind=kind, chat=chat, sizes=[Image.open(p).size for p in pictures], words=words, quiet=quiet, markup=markup))
        return SimpleNamespace(message_id=len(self.sent))

    async def send_photo(self, chat, photo, caption=None, parse_mode=None, reply_markup=None, disable_notification=None):
        return await self._take("photo", chat, [photo], caption, disable_notification, reply_markup)

    async def send_media_group(self, chat, media, disable_notification=None):
        return [await self._take("album", chat, [io.BytesIO(m.media.input_file_content) for m in media], media[0].caption, disable_notification)]

    async def send_message(self, chat, text, parse_mode=None, reply_markup=None, disable_notification=None):
        return await self._take("text", chat, [], text, disable_notification, reply_markup)

    def titles(self):
        return [s.words.split("\n")[0] for s in self.sent]


@pytest.fixture
def world(monkeypatch):
    make = stage.make_session()
    db = make()
    tid, _draft = stage.seed(db)
    tour = db.get(Tournament, tid)
    # The last of the six results came in just now, the others days ago.
    now = datetime.utcnow().replace(microsecond=0)
    played = db.query(TournamentMatch).filter_by(tournament_id=tid, status="completed").order_by(TournamentMatch.match_no).all()
    for n, fixture in enumerate(played):
        fixture.completed_at = now - timedelta(days=len(played) - 1 - n, minutes=1)
    db.commit()
    engine = db.get_bind()
    factory = stats_bot.read_only(sessionmaker(bind=engine, autoflush=False))
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(database, "get_session", factory)
    monkeypatch.setattr(database, "engine", engine)
    book.clear(), graphics.clear()
    bot, clock = Telegram(), SimpleNamespace(now=0.0)
    context = SimpleNamespace(bot=bot, application=SimpleNamespace(bot_data=dict(stats_site="https://hq.example.com", stats_main_app=True)))

    def desk():
        return A.Desk([CHAT], clock=lambda: clock.now)

    def pass_time(which, seconds=60):
        """One look now and one after ``seconds``."""
        asyncio.run(which.look(context))
        clock.now += seconds
        asyncio.run(which.look(context))
    yield SimpleNamespace(db=db, tour=tour, played=played, bot=bot, clock=clock, context=context, desk=desk, look=pass_time, engine=engine)
    db.close()


def notes(world):
    world.db.expire_all()
    return world.db.query(Note).filter_by(kind=A.KIND).order_by(Note.id).all()


def test_the_table_and_the_caps_go_out_once(world):
    desk = world.desk()
    asyncio.run(desk.look(world.context))
    assert not world.bot.sent                       # the match chat gets its result first
    world.clock.now += A.SETTLE
    asyncio.run(desk.look(world.context))
    table, caps = world.bot.sent
    assert [s.chat for s in world.bot.sent] == [CHAT, CHAT] and (table.quiet, caps.quiet) == (False, True)
    assert "Points table" in table.words and "after Match 6" in table.words and "Result 6" in table.words
    assert caps.kind == "album" and len(caps.sizes) == 2      # a card for each cap
    assert table.markup.inline_keyboard[0][0].url == f"https://t.me/HQBot?startapp=t{world.tour.id}-table"
    best = lambda figure, *order: world.db.query(TournamentPlayerStats).filter_by(tournament_id=world.tour.id).order_by(figure.desc(), *order).first()
    P = TournamentPlayerStats
    runs, wickets = best(P.bat_runs, P.bat_sixes.desc()), best(P.bowl_wickets, P.bowl_runs)
    assert f"Orange Cap:</b> {runs.name} ({runs.team_name}), {runs.bat_runs} runs" in caps.words
    assert f"Purple Cap:</b> {wickets.name} ({wickets.team_name}), {wickets.bowl_wickets} wickets" in caps.words
    # Neither a later look nor a restarted bot says it again.
    world.look(desk)
    world.look(world.desk())
    assert len(world.bot.sent) == 2
    assert [n.status for n in notes(world)] == [A.SENT] * 2


def test_the_cap_holders_are_the_season_awards_order(world):
    from services import tournament_service
    from services.s7 import caps
    lead = tournament_service.stat_leaders(world.db, world.tour.id, limit=5)
    runs, wickets = caps.standing(world.db, world.tour.id).values()
    figures = lambda rows, *names: [tuple(getattr(r, n) for n in names) for r in rows]
    assert figures(runs, "bat_runs", "bat_sixes") == figures(lead["most_runs"], "bat_runs", "bat_sixes")
    assert figures(wickets, "bowl_wickets", "bowl_runs") == figures(lead["most_wickets"], "bowl_wickets", "bowl_runs")


def test_the_next_match_brings_new_posts_and_several_at_once_only_one(world):
    desk = world.desk()
    world.look(desk)
    first = len(world.bot.sent)
    # Two results in one go, as when an admin simulates a round.
    for n in (3, 4):
        world.played[n].completed_at = datetime.utcnow() + timedelta(seconds=n)
    world.db.commit()
    world.look(desk)
    assert len(world.bot.sent) == first + 2 and "after Match 5" in world.bot.sent[first].words


def test_old_results_drafts_and_cancelled_tournaments_stay_quiet(world):
    world.tour.status = "cancelled"
    world.db.commit()
    world.look(world.desk())
    world.tour.status = "active"
    world.played[-1].completed_at = datetime.utcnow() - A.WINDOW - timedelta(minutes=1)
    world.db.commit()
    world.look(world.desk())
    assert not world.bot.sent and not notes(world)


def test_a_refused_post_is_tried_again_and_tells_the_admins_why(world):
    desk, world.bot.trouble = world.desk(), Forbidden("bot is not a member of the channel chat")
    world.look(desk)
    note, = notes(world)
    assert note.status == A.FAILED and "not a member" in note.last_error
    assert not A.handled(world.db, world.tour.id)
    world.bot.trouble = None
    world.look(desk, 5)
    assert not world.bot.sent                       # not every few seconds
    world.look(desk, A.RETRY[0])
    assert len(world.bot.sent) == 2 and all(n.status == A.SENT for n in notes(world))
    assert A.handled(world.db, world.tour.id)


def test_a_slow_answer_is_not_posted_twice(world):
    desk, world.bot.trouble = world.desk(), TimedOut()
    world.look(desk)
    world.bot.trouble = None
    world.look(desk, 1000)
    assert not world.bot.sent and all(n.status == A.SENT for n in notes(world))


def test_two_running_copies_share_the_work(world):
    key, now = "hq:table:1", datetime.utcnow()
    claim = lambda: A._claim(world.engine, world.tour.id, key, CHAT)
    note = claim()
    assert note and claim() is None                 # the other copy is on it
    world.db.query(Note).filter_by(id=note).update({"claimed_at": now - A.STUCK - timedelta(minutes=1)})
    world.db.commit()
    assert claim() == note                          # it died; take over
    A._finish(world.engine, note, "words", [5])
    assert claim() is None


def test_a_copy_that_dies_while_sending_is_taken_over(world):
    tag = A.mark_of(world.played[-1])
    note = A._claim(world.engine, world.tour.id, f"hq:table:{tag}", CHAT)       # another copy has it
    desk = world.desk()
    world.look(desk)
    assert [s.words for s in world.bot.sent if "Points table" in s.words] == []
    world.db.query(Note).filter_by(id=note).update({"claimed_at": datetime.utcnow() - A.STUCK - timedelta(minutes=1)})
    world.db.commit()
    world.look(desk, 1000)
    assert "Points table" in world.bot.sent[-1].words and len(world.bot.sent) == 2


def test_the_main_bots_channel_sender_leaves_the_notes_alone(world):
    from services import tournament_channels
    world.look(world.desk())
    world.db.query(Note).filter_by(kind=A.KIND).update({"status": A.SENDING, "claimed_at": datetime.utcnow() - timedelta(hours=1)})
    world.db.commit()
    make = sessionmaker(bind=world.engine)
    held, database.get_session = database.get_session, make
    try:
        asyncio.run(tournament_channels.dispatch(world.context))
    finally:
        database.get_session = held
    assert {n.status for n in notes(world)} == {A.SENDING}


@pytest.fixture
def seven(world):
    world.tour.special_graphics_enabled, world.tour.special_graphics_type = True, 4
    world.db.commit()
    assert season.link.enabled(world.tour)
    return world


def test_season_seven_wears_its_design_and_brings_its_milestones(seven, monkeypatch):
    monkeypatch.setitem(season.FIGURES, "bat_runs", ("RUNS", (50, 100, 150, 200), "MOST RUNS"))
    monkeypatch.setattr(season, "SEASON_SIXES", 5)
    seven.look(seven.desk())
    marks, table, caps = seven.bot.sent
    assert marks.kind == ("album" if len(marks.sizes) > 1 else "photo") and all(size == (1280, 720) for size in marks.sizes)
    assert "Points table" in table.words and caps.sizes == [(1280, 1146)] * 2 and "Cap holders" in caps.words


def test_the_main_bot_stops_posting_what_stats_hq_posts(seven, monkeypatch):
    monkeypatch.setitem(season.FIGURES, "bat_runs", ("RUNS", (50, 100, 150, 200), "MOST RUNS"))
    monkeypatch.setattr(season, "SEASON_SIXES", 5)
    match = seven.played[-1].match_id
    assert season._cards(match)                     # Stats HQ is off: the main bot still does it
    seven.look(seven.desk())
    assert season._cards(match) is None
    # Stopped or switched off, whatever it posted before: the main bot's again.
    alive = seven.db.query(Note).filter_by(event_key=A.ALIVE)
    alive.update({"claimed_at": datetime.utcnow() - A.LEASE - timedelta(seconds=1)})
    seven.db.commit()
    assert not A.handled(seven.db, seven.tour.id) and season._cards(match)
    seven.look(seven.desk())
    assert A.handled(seven.db, seven.tour.id)
    # So it is without a fresh result.
    seven.played[-1].completed_at -= timedelta(days=1)
    seven.db.commit()
    assert not A.handled(seven.db, seven.tour.id)


def test_a_new_place_has_to_be_proved_first(world):
    world.tour.announce_chat_id = -77
    world.db.commit()
    desk = A.Desk(["group"], clock=lambda: world.clock.now)
    world.look(desk)
    assert A.handled(world.db, world.tour.id)
    world.tour.announce_chat_id = -88
    world.db.commit()
    world.look(desk, A.BEAT)
    assert not A.handled(world.db, world.tour.id)


def test_what_the_main_bot_posted_is_not_posted_again(seven, monkeypatch):
    from services import scorecard_delivery
    monkeypatch.setitem(season.FIGURES, "bat_runs", ("RUNS", (50, 100, 150, 200), "MOST RUNS"))
    monkeypatch.setattr(season, "SEASON_SIXES", 5)
    match, taken = seven.played[-1].match_id, []

    async def send(bot, chat_id, photo, caption=None, **kw):
        taken.append(caption)
        return works
    monkeypatch.setattr(scorecard_delivery, "send_photo_with_retry", send)
    works = None                                    # Telegram refused it: Stats HQ may do it
    asyncio.run(season.announce(None, CHAT, match))
    works = SimpleNamespace(message_id=5)
    asyncio.run(season.announce(None, CHAT, match))
    sent = len(taken)
    asyncio.run(season.announce(None, CHAT, match))
    assert sent >= 2 and len(taken) == sent         # and never a second time itself
    seven.look(seven.desk())
    assert [t.split("</b>")[0] for t in seven.bot.titles()] == ["📊 <b>Points table", "<b>Cap holders"]


def test_a_long_album_caption_loses_whole_lines_only():
    words = "\n".join(f"❄️ <b>{'A' * 60} &amp; Co</b> reaches <b>{n}</b> in {'T' * 200}." for n in range(4))
    cut = A._fit(words)
    assert words.startswith(cut) and cut.count("\n") == 2 and cut.count("<b>") == cut.count("</b>")
    assert A._fit("short") == "short"


def test_playoffs_bring_the_bracket_then_the_champions(seven):
    from services import knockout_service, tournament_service as TS, tournament_watch
    db, tour = seven.db, seven.tour
    tour.announce_chat_id = -77
    left = db.query(TournamentMatch).filter_by(tournament_id=tour.id, status="scheduled").one()
    win = lambda fixture: TS.record_manual_result(db, fixture.id, inn1_runs=150, inn1_wickets=5, inn1_overs="20", inn2_runs=120, inn2_wickets=9, inn2_overs="20")
    win(left)
    db.commit()
    if not tour.knockout_generated:
        knockout_service.generate_knockout(db, tour.id)
        db.commit()
    tournament_watch.tick(db, tour)                 # its first look is silent
    db.commit()
    desk = seven.desk()
    seven.look(desk)
    titles = " ".join(seven.bot.titles())
    assert "Points table" in titles and "Playoffs" in titles and "Cap holders" in titles

    def play(stage_name):
        for fixture in db.query(TournamentMatch).filter_by(tournament_id=tour.id, stage=stage_name).all():
            win(fixture)
            db.commit()
    seven.bot.sent.clear()
    play("semifinal")
    # Handed over: the main bot has nothing to draw.
    assert not [p for p in tournament_watch.tick(db, tour) if p.kind in ("bracket", "champions")]
    db.commit()
    seven.look(desk)
    assert [t.split("</b>")[0] for t in seven.bot.titles()] == ["🏆 <b>Playoffs", "<b>Cap holders"]
    assert not tournament_watch._bracket_posts(db, tour, datetime.utcnow(), False)      # out, so done with
    from services import bracket_image
    assert tour.bracket_posted_key == bracket_image.state_key(db, tour.id)
    db.commit()
    seven.bot.sent.clear()
    play("final")
    assert not tournament_watch._bracket_posts(db, tour, datetime.utcnow(), False)
    db.commit()
    # Should Stats HQ stop now, both are still the main bot's to post.
    beat = db.query(Note).filter_by(event_key=A.ALIVE).one()
    was, beat.claimed_at = beat.claimed_at, datetime.utcnow() - A.LEASE * 2
    db.commit()
    left = tournament_watch._bracket_posts(db, tour, datetime.utcnow(), False)
    assert [p.kind for p in left] == ["bracket", "champions"]
    assert {p.key for p in left} <= {p.key for p in A.due(db, tour)}
    db.rollback()
    beat.claimed_at = was
    db.commit()
    seven.look(desk)
    assert "Cap winners</b> after the final" in seven.bot.titles()[1] and "are the champions of" in seven.bot.titles()[2]


def test_where_it_posts():
    good = dict(STATS_BOT_TOKEN="123456:" + "a" * 35, DATABASE_URL="sqlite:///x.db")
    chats = lambda value: stats_bot.load_settings({**good, "STATS_POST_CHAT": value}).post_chats
    assert chats("") == chats("Group") == ("group",) and chats("off") == () and chats("@one_chat, -1001234567890") == ("@one_chat", "-1001234567890")
    with pytest.raises(ValueError):
        chats("https://t.me/a_channel")


def test_the_bot_starts_looking_unless_switched_off():
    def jobs(chats):
        async def me():
            return SimpleNamespace(id=1, username="HQBot", has_main_web_app=False)
        started = []
        queue = SimpleNamespace(run_repeating=lambda job, name=None, **_: started.append(name), run_once=lambda *a, **k: None)
        asyncio.run(stats_bot._post_init(SimpleNamespace(bot=SimpleNamespace(get_me=me), job_queue=queue,
                                                         bot_data=dict(stats_health=stats_bot.Health(), stats_post_chats=chats))))
        return started
    assert "after_match" in jobs((CHAT,)) and "after_match" not in jobs(())


def test_before_the_first_wicket_there_is_only_one_cap(seven):
    seven.db.query(TournamentPlayerStats).filter_by(tournament_id=seven.tour.id).update({"bowl_wickets": 0})
    seven.db.commit()
    pictures, words, _path = A._caps(seven.db, seven.tour, seven.played[-1], False)
    assert len(pictures) == 1 and "Orange Cap" in words and "Purple" not in words


def test_the_points_table_shows_who_goes_through_and_the_match(world):
    from handlers.stats_bot import leaders_card, table_card
    from services.stats_hub import boards

    def read(card=table_card):
        board = boards.read(card(world.db, world.tour).picture())
        graphics._standings(world.db, world.tour.id, board, graphics.Cast(world.db, world.tour.id))
        return board
    board = read()
    assert (board.sections[0].through, board.match) == (0, "6") and "After Match 6" in board.subtitle     # four teams, four places: no line
    world.tour.knockout_type, world.tour.knockout_config_json = "top_n", '{"qualifiers": 2}'
    assert read().sections[0].through == 2
    # "Top two of each group" can't be read off one table of all the groups.
    world.tour.knockout_type = "groups_top2_sf"
    assert read().sections[0].through == 0
    world.tour.knockout_type = None
    assert read().sections[0].through == 0
    other = read(leaders_card)
    assert not other.match and not any(s.through for s in other.sections)


def test_the_channel_comes_before_the_group(world):
    world.tour.announce_chat_id, world.tour.news_chat_id = -1001234567890, -1009876543210
    world.db.commit()
    world.look(A.Desk(("group",), clock=lambda: world.clock.now))
    assert world.bot.sent and {s.chat for s in world.bot.sent} == {-1009876543210}


def test_it_posts_in_the_tournaments_own_group(world):
    def desk(*chats):
        return A.Desk(chats, clock=lambda: world.clock.now)
    # The same place named twice gets it once.
    here = desk("group", "-1001234567890")
    here.chats = ("group",)
    world.look(here)
    assert not world.bot.sent and not notes(world)      # no group yet
    world.tour.announce_chat_id = -1001234567890
    world.db.commit()
    here.chats = ("group", "-1001234567890")
    world.look(here, A.RETRY[0])                        # /tsetchat came after the result
    assert [(s.kind, s.chat) for s in world.bot.sent] == [("photo", -1001234567890), ("album", -1001234567890)]
    world.look(desk("group"))
    assert len(world.bot.sent) == 2
