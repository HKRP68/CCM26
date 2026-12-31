"""Every screen and button of /worldtour, through the handler."""
import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from handlers import world_tour as H
from services.world_tour import (boss, daily, game as G, moments, rewards as W, store as S, teams as T,
                                 views as V)
from tests._world_tour_world import template, world  # noqa: F401
from tests.test_world_tour_store import end_it


class Chat:
    """One captain in one chat, tapping the card that is on the screen."""

    def __init__(self, monkeypatch, tg=100):
        self.tg, self.card, self.texts, self.photos, self.alerts = tg, None, [], [], []

        async def show(update, card, fresh=False):
            self.card = card

        async def post(update, card):
            self.posts.append(card)

        async def send_message(chat_id, text, **kw):
            self.sent.append((chat_id, text))
        self.posts, self.sent, self.kind = [], [], "private"
        self.bot = SimpleNamespace(username="CricBot", send_message=send_message)
        monkeypatch.setattr(H, "_show", show)
        monkeypatch.setattr(H, "_post", post)
        self.message = SimpleNamespace(reply_text=self._text, reply_photo=self._photo)

    async def _text(self, text, **kw):
        self.texts.append(text)

    async def _photo(self, png, **kw):
        self.photos.append(png)

    def _update(self, query=None):
        return SimpleNamespace(effective_user=SimpleNamespace(id=self.tg, is_bot=False),
                               effective_message=self.message, callback_query=query,
                               effective_chat=SimpleNamespace(id=self.tg, type=self.kind))

    def send(self, *args):
        asyncio.run(H.handle(self._update(), SimpleNamespace(args=list(args), bot=self.bot)))
        return self

    def data(self, data):
        async def answer(text=None, show_alert=False):
            self.alerts.append(text)
        asyncio.run(H.handle(self._update(SimpleNamespace(data=data, answer=answer)),
                             SimpleNamespace(args=[], bot=self.bot)))
        return self

    def accept(self, data=None, token=None):
        async def answer(text=None, show_alert=False):
            self.alerts.append(text)
        query = SimpleNamespace(data=data, answer=answer) if data else None
        asyncio.run(H.accept(self._update(query), SimpleNamespace(args=[], bot=self.bot), token))
        return self

    @property
    def buttons(self):
        return {b.text: b.callback_data for row in self.card.keys for b in row}

    def tap(self, words):
        return self.data(next(d for t, d in self.buttons.items() if words in t))

    def check(self):
        """What Telegram would refuse, and what a player should never read."""
        for row in self.card.keys:
            assert 1 <= len(row) <= 4
            for b in row:
                if b.url:
                    assert b.url.startswith("https://t.me/") and " " not in b.url
                    continue
                assert len(b.callback_data.encode()) <= 64 and H.parse(b.callback_data, self.tg)
        plain = re.sub(r"<[^>]+>", "", self.card.html)
        assert len(self.card.html) < 12_000
        assert not re.search(r"\bNone\b|\{|\}|\bnan\b", plain), plain
        return plain


@pytest.fixture()
def chat(world, monkeypatch):  # noqa: F811
    from services.world_tour import cabinet, picture
    monkeypatch.setattr(picture, "render", lambda g, uid: b"png")
    monkeypatch.setattr(cabinet, "render", lambda data, uid: b"cabinet")
    return Chat(monkeypatch)


def test_from_the_command_to_a_result(chat):
    chat.send().check()
    chat.tap("T20").check()
    chat.tap("Netherlands 2009").check()
    chat.tap("Go to the toss").check()
    chat.tap("Heads").check()
    if "🏏 Bat first" in chat.buttons:
        chat.tap("Bat first").check()
    chat.tap("Next wicket").check()
    for _ in range(90):
        if "↻ Play them again" in chat.buttons:
            break
        chat.tap("Ask the coach").check()
    assert "↻ Play them again" in chat.buttons and chat.photos == [b"png"]
    assert not chat.texts and not [a for a in chat.alerts if a]


@pytest.mark.parametrize("fmt", ["odi", "test"])
def test_a_long_match_shows_every_moment(chat, fmt):
    side = T.ladder(fmt)[0].name
    chat.send(fmt).tap(side).tap("Go to the toss").tap("Heads")
    if "🏏 Bat first" in chat.buttons:
        chat.tap("Bat first")
    chat.tap("Next wicket" if fmt == "odi" else "To stumps")
    for _ in range(120):
        chat.check()
        if chat.photos:
            break
        chat.tap("follow-on" if "🔁 Enforce the follow-on" in chat.buttons else "Ask the coach")
    assert chat.photos


def test_the_daily_from_start_to_board(chat, monkeypatch):
    monkeypatch.setattr(daily, "number", lambda now=None: 3)
    chat.send("daily").check()
    chat.tap("Start the chase").check()
    for _ in range(6):
        if chat.photos:
            break
        chat.tap("Ultra").check()
    assert "Chase" in chat.check()
    assert "You: 1." in chat.tap("Today's board").check()
    chat.tap("Day 2").check()
    chat.tap("World Tour").check()
    assert "✅ Daily chase" in chat.buttons
    chat.tap("Daily chase").tap("My scorecard").check()


def test_a_great_moment_ball_by_ball(chat):
    chat.send("moments").check()
    for m in moments.MOMENTS:
        chat.tap(m.title).check()
        chat.tap("Great moments").check()
    chat.tap("One run from the final").tap("Take over")
    assert "205/9" in chat.check()
    for _ in range(40):
        if chat.photos:
            break
        chat.tap("Ask the coach").check()
    assert "What really happened" in chat.check()
    chat.tap("Try it again").check()
    chat.tap("Give up").check()
    assert "Great moments" in chat.tap("Yes, give up").check()


def test_the_boss_from_start_to_board(chat):
    chat.send("boss").check()
    chat.tap("Face the boss").check()
    chat.tap("5 overs")
    for _ in range(60):
        if chat.photos:
            break
        chat.tap("Ask the coach").check()
    assert "2 attempts left" in chat.check()
    assert "You: 1." in chat.tap("Board").check()
    chat.send("boss").tap("Face the boss").tap("Give up").tap("Yes, give up")
    assert "1 attempt left" in chat.check()


def test_a_challenge_in_a_group(chat, monkeypatch):
    chat.kind = "supergroup"
    chat.send("duel").check()
    chat.tap("New challenge").check()
    chat.tap("India 2007").check()
    chat.tap("Same XI").check()
    assert "Send to a friend" in " ".join(t for t in chat.buttons) and len(chat.posts) == 1
    invite = chat.posts.pop().keys[0][0].callback_data
    from services.button_access import is_shared_callback_data
    assert is_shared_callback_data(invite)
    chat.accept(invite)                                     # one's own
    assert "own challenge" in chat.alerts[-1] and not chat.posts
    chat.tap("Play my ten overs").check()
    chat.tap("5 overs")

    def play():
        for _ in range(60):
            if chat.photos:
                return chat.photos.clear()
            chat.tap("Ask the coach").check()
    play()
    assert "Nobody has taken" in chat.check()
    host, chat.tg = chat.card, 300
    chat.accept(invite)
    assert "has taken the challenge" in chat.card.html and chat.sent[-1][0] == 100
    chat.card = chat.posts.pop()
    assert "has played" in chat.check()
    chat.tap("Play my ten overs").tap("5 overs")
    play()
    assert chat.sent[-1][0] == 100 and "is over" in chat.sent[-1][1] and "None" not in chat.sent[-1][1]
    chat.tap("The challenge").check()
    chat.tap("Challenges").check()
    chat.accept(token="0" * 12)                             # a link from nowhere
    assert "does not exist" in chat.texts[-1]


def test_the_reminder_button(chat):
    chat.send("daily").tap("Remind me").check()
    chat.tap("Stop the evening reminder").check()
    assert any("Remind me" in t for t in chat.buttons)


def test_every_other_page(chat, monkeypatch):
    for page in ("top", "records", "me", "history", "rewards", "badges", "cabinet"):
        chat.send(page).check()
    end_it(monkeypatch)
    for fmt in T.FORMATS:
        for stage in T.ladder(fmt):
            chat.send(fmt).data(f"wtr:100:go:{stage.id}:0")
            view = S.run(S.resume, 100, fmt)
            S.act(100, fmt, view["revision"], "coach")
    text = chat.data("wtr:100:g:test").check()
    assert "TRIPLE CROWN" in text
    for page in ("top", "records", "me", "history", "rewards", "badges", "cabinet"):
        chat.send(page).check()
    assert "Next ›" in chat.send("history").buttons
    chat.tap("Next ›").check()
    chat.send("t20").check()
    chat.tap("Title defence 1").check()
    chat.tap("Netherlands").check()
    assert "Defence 1" in chat.tap("Go to the toss").check()
    assert "👑" in chat.send("me").check()


def test_leaving_giving_up_and_a_double_tap(chat):
    chat.send("t20").tap("Netherlands").tap("Go to the toss")
    toss = chat.buttons["🪙 Heads"]
    chat.data(toss)
    chat.data(toss)                     # the same button again
    assert "earlier moment" in chat.alerts[-1] and "🪙 Heads" not in chat.buttons
    chat.tap("Save and leave")
    assert "▶️ T20" in chat.buttons
    chat.tap("▶️ T20").tap("Continue against").tap("Give up").check()
    chat.tap("Back to the match").tap("Give up").tap("Yes, give up").check()
    assert "🪙 Go to the toss" in chat.buttons


def test_only_the_owner_may_tap_and_nonsense_is_refused(chat):
    chat.data("wtr:200:home")
    assert "another captain" in chat.alerts[-1] and chat.card is None
    for bad in ("wtr:100", "wtr:100:", "wtr:100:zz", "wtr:100:lad:t20", "wtr:100:lad:t20:99",
                "wtr:100:st:nobody:0", "wtr:100:m:t20:x:coach", "wtr:100:m:moon:1:coach",
                "wtr:100:g:t20:5", "wtr:100:top:-1", "wtr:100:dt:0", "wtr:100:dt:99999",
                "wtr:100:go:t20-all:0", "wtr:100:g:odi"):
        chat.data(bad)
        assert chat.alerts[-1], bad
        assert chat.card is None, bad
    chat.send("nonsense")
    assert "Try /worldtour" in chat.texts[-1]


def test_a_picture_that_fails_does_not_hide_the_result(chat, monkeypatch):
    from services.world_tour import cabinet, picture
    monkeypatch.setattr(picture, "render", lambda g, uid: 1 / 0)
    chat.send("t20").tap("Netherlands").tap("Go to the toss")
    end_it(monkeypatch)
    chat.tap("Heads")
    assert "Riders win" in chat.check() and not chat.photos


@pytest.mark.parametrize("fmt", [*T.FORMATS, "daily", "moment", "boss"])
def test_the_picture_is_drawn(world, fmt):  # noqa: F811
    """With a crest of the captain's own, for every kind of match, a cup included."""
    from io import BytesIO
    from PIL import Image
    from services.world_tour import picture
    from tests.test_world_tour_game import begin, finish
    if fmt == "daily":
        g = finish(G.new_chase(daily.chase(2), "tour-2"), "1")
        g.update(day=2, reward=dict(coins=2000, gems=0))
    elif fmt == "moment":
        g = finish(G.new_moment(moments.BY_ID["ind24"]), "1")
        g["reward"] = dict(coins=1000, gems=0)
    elif fmt == "boss":
        foe = boss.of(1)
        g = finish(G.new_short("boss", "Riders", T.build_xi(T.BY_ID["t20-aus21"], base_id=1), foe,
                               T.build_xi(foe), boss.OVERS, "x"), "5")
        g.update(week=1, reward=dict(coins=3000, gems=0))
    else:
        g = finish(begin(T.ladder(fmt)[0].id), "d" if fmt == "test" else "5")
        g["reward"] = dict(coins=7500, gems=20)
    plain = Image.open(BytesIO(picture.render(g, 1)))
    g["reward"]["title"] = True
    assert plain.width == 1280 and plain.height > 800
    if fmt in T.FORMATS:
        gold = Image.open(BytesIO(picture.render(g, 1)))
        assert gold.width > plain.width
        assert all(abs(x - y) < 6 for x, y in zip(gold.getpixel((3, 3)), picture.GOLD))   # a JPEG


def _photo_of(card):
    """The approach picture of a card, from its signed link to its bytes."""
    from services import ispl_card_image
    media = [b["photo"]["media"] for b in card.blocks if b["type"] == "photo"]
    assert len(media) == 1
    return ispl_card_image.jpeg_for(media[0].rsplit("/", 1)[1].removesuffix(".jpg"))


@pytest.mark.parametrize("fmt", list(T.FORMATS))
def test_the_approach_card_leads_with_a_picture(chat, monkeypatch, fmt):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    chat.send(fmt).tap(T.ladder(fmt)[0].name).tap("Go to the toss")
    assert not [b for b in chat.card.blocks if b["type"] == "photo"]     # nothing to draw at the toss
    chat.tap("Heads")
    if "🏏 Bat first" in chat.buttons:
        chat.tap("Bat first")
    for _ in range(4):
        assert _photo_of(chat.card).startswith(b"\xff\xd8")
        assert "🔔" in chat.check() and "Stars:" in chat.card.html       # the words are still all there
        folded = next(b for b in chat.card.blocks if b["type"] == "details")
        assert "The figures in words" in str(folded)
        chat.tap("Ask the coach")


def test_a_bowler_or_a_pace_does_not_change_the_picture():
    """Those taps should be quick, and the button already shows the choice."""
    from services.world_tour import board
    from tests.test_world_tour_game import begin
    g = begin("t20-ned09")
    while G.turn(g) != "bowl":
        G.play(g, "coach")
    G.play(g, "coach")
    before = board.view(g, 1)
    G.play(g, "pace.5")
    G.play(g, "bowler.2")
    assert board.view(g, 1) == before


def test_ball_by_ball_there_is_one_picture_an_over(monkeypatch):
    from tests.test_world_tour_game import begin
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    g = begin("t20-ned09")
    G.play(g, "pace.b")
    seen = {True: 0, False: 0}
    while len(g["live"]["over_runs"]) < 3 and g["live"]["innings"] == 1:
        card = V.match(100, dict(game=g, slot="t20", revision=1, uid=1))
        going = bool(g["live"].get("over_in_progress"))
        assert ("photo" in {b["type"] for b in card.blocks}) is not going
        assert "🔔" in card.html and (not going or "This over:" in card.html)
        seen[going] += 1
        G.play(g, "coach")
    assert seen[False] == 3 and seen[True] >= 15


def test_the_approach_picture_is_uploaded_once(monkeypatch):
    from services import ispl_card_sender as sender
    from tests.test_world_tour_game import begin
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    sender._file_ids.clear()
    card = V.match(100, dict(game=begin("t20-ned09"), slot="t20", revision=1, uid=1))
    sent = []

    async def send(endpoint, body, **kw):
        sent.append(body)
        return {"rich_message": {"blocks": [{"type": "photo", "photo": [{"file_id": "kept"}]}]}}
    payload = {"chat_id": 5, "rich_message": {"blocks": card.blocks}}
    for _ in range(2):
        asyncio.run(sender.post(object, send, "sendRichMessage", payload))
    assert sender.ATTACHMENT in sent[0] and sender.ATTACHMENT not in sent[1]
    assert sent[1]["rich_message"]["blocks"][1]["photo"]["media"] == "kept"


def test_a_team_name_the_fonts_lack_is_not_left_blank():
    from services.world_tour import look
    hindi, plain = look.sides("मुंबई के शेर", "India 2024")[0], look.sides("Riders", "India 2024")[0]
    assert (look.called(hindi), hindi.code) == ("My XI", "XI") and look.called(plain) == "Riders"


def test_without_a_picture_the_card_is_in_words(monkeypatch):
    from services.world_tour import board
    from tests.test_world_tour_game import begin
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setattr(board, "view", lambda *a: 1 / 0)
    card = V.match(100, dict(game=begin("t20-ned09"), slot="t20", revision=1, uid=1))
    kinds = {b["type"] for b in card.blocks}
    assert "photo" not in kinds and "table" in kinds


def test_a_locked_account_can_look_but_not_play():
    from services.tournament_only_guard import _callback_action
    context = SimpleNamespace(bot_data={})
    for data, plays in (("wtr:1:home", False), ("wtr:1:st:t20-ned09:0", False), ("wtr:1:day", False),
                        ("wtr:1:go:t20-ned09:0", True), ("wtr:1:gd", True), ("wtr:1:m:t20:3:coach", True)):
        assert (_callback_action(data, context, 1) is not None) is plays, data
