"""Native Events cards, compatible fallbacks, and the real command surfaces."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from html.parser import HTMLParser

import pytest
from sqlalchemy import select
from telegram.error import BadRequest, RetryAfter, TimedOut

from handlers import competition_universe, event_competitions as chat
from handlers.event_competition_cards import render
from models_events import StudioFixture
from services import event_rich as E, event_studio_competition as play, rich_message as R
from tests.test_event_competitions import _new, _users
from tests.test_event_studio import NOW, sessions  # noqa: F401


def flat(blocks):
    for block in blocks:
        yield block
        yield from flat(block.get("blocks", []))


class ClassicTags(HTMLParser):
    def handle_starttag(self, tag, attrs):
        assert tag in ("b", "i", "u", "s", "code", "a", "tg-spoiler", "pre", "blockquote"), tag


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint_available", [True, False])
async def test_native_blocks_or_classic_html(monkeypatch, endpoint_available):
    monkeypatch.setattr(R.config, "RICH_TEXT_ENABLED", True)
    blocks = [E.title("Cups & <Franchises>"), E.grid(["Team", "Pts"], [["North & <West>", 7]]),
              R.details("Fixtures", [R.paragraph(R.code("2.4"))])]
    text, _, _ = E.panel(blocks, [])
    ClassicTags().feed(text)
    assert "North &amp; &lt;West&gt;" in text

    class Bot:
        _post = AsyncMock(return_value={"message_id": 42, "date": 1, "chat": {"id": 7, "type": "private"}})
        send_message = AsyncMock(return_value=SimpleNamespace(message_id=43))

    bot = Bot()
    if not endpoint_available:
        bot._post.side_effect = BadRequest("Method not found")
    message = await R.send_rich_message(bot, 7, blocks, text, strict_transport=True)
    endpoint, payload = bot._post.await_args.args
    assert endpoint == "sendRichMessage" and "parse_mode" not in payload
    assert payload["rich_message"]["blocks"][1]["type"] == "table"
    if endpoint_available:
        assert message.message_id == 42
        bot.send_message.assert_not_called()
    else:
        assert message.message_id == 43
        assert bot.send_message.await_args.kwargs["parse_mode"] == "HTML"
        assert "&lt;West&gt;" in bot.send_message.await_args.args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [TimedOut("No confirmation"), RetryAfter(10)])
async def test_durable_delivery_avoids_fallback_after_uncertain_send(monkeypatch, error):
    monkeypatch.setattr(R.config, "RICH_TEXT_ENABLED", True)
    bot = SimpleNamespace(_post=AsyncMock(side_effect=error), send_message=AsyncMock())
    with pytest.raises(type(error)):
        await R.send_rich_message(bot, 7, [E.title("End of Over 1")], "<b>End of Over 1</b>", strict_transport=True)
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_registered_event_dashboard_commands_render_with_live_data(sessions, monkeypatch):
    from datetime import datetime
    from services import event_studio as studio
    from tests.test_event_studio import _publish, _seed

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return NOW

    monkeypatch.setattr(chat, "get_session", sessions)
    monkeypatch.setattr(chat, "datetime", Clock)
    monkeypatch.setenv("EVENT_STUDIO_MULTIPLAYER", "1")

    with sessions() as db:
        config = _seed(db)
        config.update(objective_scope="tournament", objective_preset="custom", mode=["tournament_team"], objectives=[],
                      tournament_objectives=[{"id": "record", "metric": "played_matches", "target": 1, "stars": 4}])
        config["competition"].update(news=True, honour_board=True, manager_profile=True, dressing_room=True)
        event = _publish(db, studio.generate(config, "all"))
        owner, other = _users(db)
        play.create(db, owner, event.id, "solo", "team-0", NOW)
        event_id, owner_tg, other_tg = event.id, owner.telegram_id, other.telegram_id
        db.commit()

    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))

    def update(command, tg=owner_tg, chat_type="private"):
        return SimpleNamespace(effective_user=SimpleNamespace(id=tg),
            effective_chat=SimpleNamespace(id=tg, type=chat_type),
            effective_message=SimpleNamespace(text=f"/{command}", reply_text=AsyncMock()))

    for command in (*chat.SECTIONS, "event", "events", "liveevents", "hotevents", "eventjoin", "eventroom", "eventlobby", "eventhelp"):
        bot.send_message.reset_mock()
        item = update(command)
        await chat.command(item, SimpleNamespace(args=[str(event_id)] if command in chat.SECTIONS else [],
                                                 bot=bot, user_data={}))
        assert not item.effective_message.reply_text.called, command
        bot.send_message.assert_awaited()
        payload = bot.send_message.await_args.args[1]
        assert "could not load" not in payload.lower(), command
        ClassicTags().feed(payload)
        markup = bot.send_message.await_args.kwargs.get("reply_markup")
        if markup:
            assert all(len(key.callback_data.encode()) <= 64 for row in markup.inline_keyboard for key in row if key.callback_data)

    for target, table in (("home", True), ("table", True), ("stats", False), ("rewards", True),
                          ("objectives", False), ("dressing", True), ("news", False), ("history", False)):
        _, _, blocks = chat._dispatch(owner_tg, owner_tg, True,
            ["panel", str(owner_tg), str(event_id), target, "0"], {})
        if table and (target != "rewards" or len(blocks) > 5):
            assert any(node["type"] == "table" for node in flat(blocks)), target

    with pytest.raises(ValueError, match="own"):
        chat._dispatch(other_tg, -50, False, ["panel", str(owner_tg), str(event_id), "home", "0"], {})


def test_large_round_filter_and_player_stats_keep_unavailable_fields_missing():
    roster = "Long & <Cricketer> " * 6
    def nav(label, section, page=0):
        return SimpleNamespace(text=label, callback_data=f"{section}:{page}")
    rows = [{"round": n // 8 + 1, "key": f"r{n}", "id": n, "home": roster, "away": "Away",
             "personal": n % 7 == 0, "result": None, "status": "scheduled", "can_start": False,
             "stage": "playoff" if n >= 400 else "league", "opens_at": NOW.isoformat(),
             "deadline": (NOW + timedelta(hours=2)).isoformat(), "pitch": "Dry", "venue": "London",
             "dependencies": ["rank:1", "rank:2"]} for n in range(480)]
    view = {"name": "Big league", "fixtures": rows, "timezone": "UTC", "statistics": {
        "batting": [{"player_id": 4, "name": roster, "version": "Base", "runs": 0, "balls": 1, "fours": 0, "sixes": 0}],
        "bowling": []}}
    blocks, buttons = render(view, "fxplay", 2, nav, lambda *_: None, private=True)
    assert len([block for block in flat(blocks) if block["type"] == "table"]) == 5
    assert any(key.text == "Previous" for row in buttons for key in row)
    assert "League seed 1" in E.compatibility_html(blocks)
    blocks, _ = render(view, "player", 4, nav, lambda *_: None, private=True)
    html = E.compatibility_html(blocks)
    assert "Average · —" in html and "Runs · 0" in html
    assert "Bowling strike rate" not in html and "&lt;Cricketer&gt;" in html


def test_competition_universe_controls_filters_and_private_collection(sessions, monkeypatch):
    monkeypatch.setenv("COMPETITION_UNIVERSE", "1")
    monkeypatch.setenv("COMPETITION_UNIVERSE_RANKINGS", "1")
    monkeypatch.setenv("COMPETITION_UNIVERSE_COLLECTION", "1")
    monkeypatch.setattr(competition_universe, "get_session", sessions)
    with sessions() as db:
        event = _new(db)
        host = _users(db)[0]
        room = play.create(db, host, event.id, "solo", "team-0", NOW)
        assert db.scalar(select(StudioFixture.id).where(StudioFixture.competition_id == room.id))
        telegram_id = host.telegram_id
        db.commit()
    for section in ("directory", "rankings", "collection"):
        text, keyboard, blocks = competition_universe._screen(telegram_id, section, scope="live", fmt="T20")
        assert blocks and text and keyboard
        assert any(key.callback_data and key.callback_data.endswith(":live:T20")
                   for row in keyboard.inline_keyboard for key in row)
    with pytest.raises(ValueError, match="private"):
        competition_universe._screen(telegram_id, "collection", private=False)


@pytest.mark.asyncio
async def test_posted_rich_lobby_uses_same_message_and_never_embeds_private_code(sessions, monkeypatch):
    from datetime import datetime
    from services import event_studio_lobby_card as cards

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return NOW

    monkeypatch.setattr(cards, "get_session", sessions)
    monkeypatch.setattr(cards, "datetime", Clock)
    monkeypatch.setattr(R.config, "RICH_TEXT_ENABLED", True)
    monkeypatch.setenv("EVENT_STUDIO_MULTIPLAYER", "1")
    with sessions() as db:
        event = _new(db, teams=3)
        host, guest = _users(db)
        room = play.create(db, host, event.id, "multi", "team-0", NOW, chat_id=-809)
        room_id = room.id
        db.commit()
    bot = SimpleNamespace(_post=AsyncMock(side_effect=[
        {"message_id": 47, "date": 1, "chat": {"id": -809, "type": "group"}}, True]),
        send_message=AsyncMock(), edit_message_text=AsyncMock())
    await cards.send_due(bot, limit=1)
    with sessions() as db:
        _, guest = _users(db)
        play.change_lobby(db, guest, room_id, "claim", NOW, team="team-1", chat_id=-809)
        db.commit()
    await cards.send_due(bot, limit=1)
    send, edit = [call.args for call in bot._post.await_args_list]
    assert send[0] == "sendRichMessage" and edit[0] == "editMessageText" and edit[1]["message_id"] == 47
    assert any(row["type"] == "table" for row in edit[1]["rich_message"]["blocks"])
    assert "Lobby code" not in E.compatibility_html(edit[1]["rich_message"]["blocks"])
    assert edit[1]["reply_markup"]
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_committed_over_is_sent_natively_once_from_outbox(sessions, monkeypatch):
    from datetime import datetime
    from services import event_studio_broadcast as delivery

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return NOW

    monkeypatch.setattr(delivery, "get_session", sessions)
    monkeypatch.setattr(delivery, "datetime", Clock)
    monkeypatch.setattr(R.config, "RICH_TEXT_ENABLED", True)
    with sessions() as db:
        state = {}
        text = "<b>End of Over 1</b>\n<blockquote expandable>0.1 FOUR!</blockquote>"
        delivery._capture(state, "over:1-1", text=text)
        delivery.enqueue(db, "competition", 76, state, [-801], NOW)
        db.commit()
    bot = SimpleNamespace(_post=AsyncMock(return_value={"message_id": 52, "date": 1, "chat": {"id": -801, "type": "group"}}),
                          send_message=AsyncMock())
    for _ in range(2):
        await delivery.send_due(bot, "competition", 76)
    bot._post.assert_awaited_once()
    _, data = bot._post.await_args.args
    assert any(row["type"] == "details" for row in data["rich_message"]["blocks"])
    bot.send_message.assert_not_called()
