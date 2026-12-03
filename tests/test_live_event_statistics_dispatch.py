"""Dispatch real Telegram updates against the production Live Event registration."""

import json
from itertools import count

import pytest
from sqlalchemy import select
from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest

from handlers import event_competitions as events
from models import Player
from models_events import StudioCompetition, StudioEvent, StudioFixture, StudioFixtureResult
from services import event_studio as studio, event_studio_competition as play, rich_message as rich
from tests.test_event_competitions import _users
from tests.test_event_studio import NOW, _publish, _seed, sessions  # noqa: F401
from tests.test_live_event_expansion import _finish


COMMANDS = {
    "eventstats": "Most Runs",
    "eventtournamentstats": "Most Runs",
    "eventstatstour corbin": "Corbin Bosch",
    "eventplayer@event_bot CORBIN": "Corbin Bosch",
    "eventteamstats": "Team Statistics",
    "eventrecords": "Tournament Records",
}


class BotAPI(BaseRequest):
    """Capture actual Bot API payloads without making network requests."""

    read_timeout = 1.0
    me = {"id": 901, "is_bot": True, "first_name": "Events", "username": "event_bot"}

    def __init__(self):
        self.calls = []
        self.sent = count(100)
        self.reject_rich = False

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **timeouts):
        endpoint = url.rsplit("/", 1)[-1]
        params = request_data.parameters if request_data else {}
        self.calls.append((endpoint, params))
        if endpoint == "getMe":
            result = self.me
        elif endpoint == "answerCallbackQuery":
            result = True
        elif endpoint in ("sendRichMessage", "editMessageText", "sendMessage"):
            if self.reject_rich and "rich_message" in params:
                return 404, b'{"ok":false,"error_code":404,"description":"Not Found"}'
            result = {"message_id": params.get("message_id") or next(self.sent), "date": 1_760_000_000,
                      "chat": {"id": params["chat_id"], "type": "private"}, "from": self.me,
                      "text": params.get("text", "Live Events")}
        else:
            raise AssertionError(f"Unexpected Bot API method {endpoint}")
        return 200, json.dumps({"ok": True, "result": result}).encode()


def _find_button(payload, prefix):
    rows = [block["buttons"] for block in payload.get("rich_message", {}).get("blocks", ())
            if block["type"] == "buttons"]
    rows.extend(payload.get("reply_markup", {}).get("inline_keyboard", ()))
    return next(button["callback_data"] for row in rows for button in row
                if button.get("text", "").startswith(prefix))


def _recorded_tournament(db):
    config = _seed(db, 4)
    corbin = db.get(Player, config["teams"][3]["players"][0])
    corbin.name = "Corbin Bosch"
    config.update(objective_scope="tournament", mode=["tournament_team"], objectives=[], milestones=[])
    config["competition"].update(match_rewards=False)
    draft = studio.generate(studio.normalize(config), "all")
    event = _publish(db, draft)
    owner, guest = _users(db)
    room = play.create(db, owner, event.id, "multi", "team-0", NOW)
    play.change_lobby(db, guest, room.id, "claim", NOW, team="team-1", invite=room.invite)
    config = play._config(db, room)
    play._start(db, room, event, config, NOW)
    fixtures = {(row.home, row.away): row for row in
                db.scalars(select(StudioFixture).filter_by(competition_id=room.id))}
    expected = ({"team-0": "human", "team-1": "human"}, {"team-0": "human", "team-2": "ai"},
                {"team-2": "ai", "team-3": "ai"})
    for controllers in expected:
        fixture = next(row for pair, row in fixtures.items() if set(pair) == set(controllers))
        _finish(db, room, event, fixture, config, fixture.opens_at)
        assert db.get(StudioFixtureResult, fixture.id).detail["scorecard"]["controllers"] == controllers
    db.commit()
    return event.id, owner.telegram_id, guest.telegram_id, draft


@pytest.mark.asyncio
async def test_live_event_commands_and_tournament_buttons_dispatch(sessions, monkeypatch):
    from bot import register_live_event_handlers
    from services.command_catalog import COMMAND_CATEGORIES

    monkeypatch.setattr(events, "get_session", sessions)
    monkeypatch.setattr(rich.config, "RICH_TEXT_ENABLED", True)
    monkeypatch.setenv("EVENT_STUDIO_MULTIPLAYER", "1")
    rich.reset_support_latch()
    with sessions() as db:
        event_id, owner, guest, config = _recorded_tournament(db)
    wire = BotAPI()
    app = Application.builder().token("901:events-test").request(wire).get_updates_request(wire).build()
    register_live_event_handlers(app)
    errors = []

    async def collect_error(update, context):
        errors.append(context.error)

    app.add_error_handler(collect_error)
    update_ids = count(1)

    async def send(text=None, *, user=owner, callback=None):
        start = len(wire.calls)
        update_id = next(update_ids)
        sender = {"id": user, "first_name": "Manager", "is_bot": False}
        message = {"message_id": update_id, "date": 1_760_000_000, "chat": {"id": owner, "type": "private"}}
        if callback:
            update = {"callback_query": {"id": str(update_id), "from": sender, "chat_instance": "event-chat",
                                         "data": callback, "message": {**message, "from": wire.me, "text": "Live Events"}}}
        else:
            update = {"message": {**message, "chat": {"id": user, "type": "private"}, "from": sender, "text": text,
                                  "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]}}
        await app.process_update(Update.de_json({"update_id": update_id, **update}, app.bot))
        assert not errors
        responses = [(endpoint, payload) for endpoint, payload in wire.calls[start:]
                     if endpoint in ("sendRichMessage", "editMessageText", "sendMessage")]
        assert responses, f"/{text} produced no Telegram reply"
        return responses[-1]

    def check_payload(endpoint, payload, command, expected):
        assert endpoint in ("sendRichMessage", "editMessageText")
        blocks = payload["rich_message"]["blocks"]
        assert expected in json.dumps(blocks, ensure_ascii=False)
        if command.startswith(("eventplayer", "eventstatstour")):
            for section in ("Batting", "Bowling", "Fielding", "Awards and Performance", "Recent Form",
                            "Match-by-Match Performance"):
                detail = next(block for block in blocks if block["type"] == "details" and section in str(block["summary"]))
                assert any(child["type"] == "table" for child in detail["blocks"])
            assert _find_button(payload, "View Scorecard")
        elif command == "eventrecords":
            sections = [block for block in blocks if block["type"] == "details"]
            assert all(any(group in str(block["summary"]) for block in sections)
                       for group in ("Batting", "Bowling", "Performance"))
        else:
            assert any(block["type"] == "table" for block in blocks)
        if command == "eventteamstats":
            table = next(block for block in blocks if block["type"] == "table")
            # A team that only appeared in the AI-only fixture has a full team row.
            assert any(row[0].get("text") == "Team 3" and row[1]["text"] == "1" for row in table["cells"])

    async with app:
        with sessions() as db:
            recorded = db.get(StudioEvent, event_id)
            room_id = db.scalar(select(StudioCompetition.id).filter_by(event_id=event_id))
            fixture = db.scalar(select(StudioFixture).join(StudioFixtureResult)
                                .where(StudioFixture.competition_id == room_id,
                                       StudioFixture.telegram_command.is_not(None)))
            fixture_command = fixture.telegram_command
            event_command = recorded.command_id
        _, opened = await send(f"/EVENT_{event_command}@event_bot")
        assert "Summer Cup" in json.dumps(opened)
        _, archived = await send(f"/{fixture_command}")
        assert any(block['type'] == 'table' for block in archived['rich_message']['blocks'])
        for command, expected in COMMANDS.items():
            check_payload(*(await send("/" + command)), command, expected)
        _, team_panel = await send("/eventteamstats")
        _, team_only = await send(callback=_find_button(team_panel, "Team 3"))
        _, leaders = await send(callback=_find_button(team_only, "Team player leaderboards"))
        _, performance = await send(callback=_find_button(leaders, "Performance"))
        _, appearances = await send(callback=_find_button(performance, "🎮 Most Matches"))
        assert "Corbin Bosch" in json.dumps(appearances, ensure_ascii=False)
        _, help_payload = await send("/eventhelp")
        catalogue = next(lines for name, lines in COMMAND_CATEGORIES if name == "Events")
        for command in events.STATS_COMMANDS:
            assert f"/{command}" in json.dumps(help_payload)
            assert any(f"/{command}" in line for line in catalogue)
        _, missing = await send("/eventplayer nonexistent")
        assert "No player matches" in json.dumps(missing)
        endpoint, missing_event = await send("/eventrecords 999999")
        assert endpoint == "sendMessage" and "unavailable to you" in missing_event["text"]

        with sessions() as db:
            first_room = db.scalar(select(StudioCompetition).filter_by(event_id=event_id))
            first_event = db.get(StudioEvent, event_id)
            for fixture, result in play._rows(db, first_room):
                if result is None:
                    play._finish(db, fixture, first_room, first_event, play._config(db, first_room),
                                 "no_result", fixture.deadline, reason="deadline")
            another = studio.create(db, "Winter Cup", "winter-cup", "operator", config)
            studio.publish(db, another, 1, "operator", NOW)
            play.create(db, _users(db)[0], another.id, "solo", "team-0", NOW)
            db.commit()
        for command, expected in COMMANDS.items():
            _, picker = await send("/" + command)
            assert "Choose a joined Live Event tournament" in json.dumps(picker)
            assert _find_button(picker, "Winter Cup")
            selected = _find_button(picker, "Summer Cup")
            assert len(selected.encode()) <= 64
            check_payload(*(await send(callback=selected)), command, expected)
        _, picker = await send("/eventplayer corbin")
        _, other_tournament = await send(callback=_find_button(picker, "Winter Cup"))
        assert "No player matches" in json.dumps(other_tournament)
        _, foreign = await send(user=guest, callback=_find_button(picker, "Summer Cup"))
        assert "Open your own /event menu" in foreign["text"]

        wire.reject_rich = True
        endpoint, fallback = await send(f"/eventstatstour {event_id} corbin")
        assert endpoint == "sendMessage" and fallback["parse_mode"] == "HTML"
        assert "Corbin Bosch" in fallback["text"] and "<blockquote expandable>" in fallback["text"]
        assert fallback["reply_markup"]["inline_keyboard"]


@pytest.mark.asyncio
async def test_each_stats_command_explains_when_no_tournament_is_joined(sessions, monkeypatch):
    from bot import register_live_event_handlers

    monkeypatch.setattr(events, "get_session", sessions)
    with sessions() as db:
        _seed(db)
        db.commit()
        user = _users(db)[0].telegram_id
    wire = BotAPI()
    app = Application.builder().token("901:events-test").request(wire).get_updates_request(wire).build()
    register_live_event_handlers(app)
    async with app:
        for index, command in enumerate(COMMANDS, 1):
            wire.calls.clear()
            text = "/" + command
            await app.process_update(Update.de_json({
                "update_id": index, "message": {
                    "message_id": index, "date": 1_760_000_000, "text": text,
                    "chat": {"id": user, "type": "private"}, "from": {"id": user, "first_name": "Player", "is_bot": False},
                    "entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}],
                },
            }, app.bot))
            assert any(method == "sendMessage" and "no joined Live Event tournaments" in data["text"]
                       and "/event" in data["text"] for method, data in wire.calls), command
