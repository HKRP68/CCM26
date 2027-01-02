"""Drive official matches and group registration through the production services."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from telegram import InlineKeyboardButton

from engine import match_random
from handlers import cipl_play, event_competitions as telegram
from models import User
from models_events import (StudioCompetition, StudioFixture, StudioFixtureResult, StudioLobbyCard,
                           StudioMatchBroadcast, StudioMatchPicker, StudioParticipant)
from services import cipl_match, cipl_picks as picks, event_studio as studio, event_studio_competition as play
from services import event_studio_broadcast as broadcast, event_studio_lobby_card as lobby_card
from tests.test_event_competitions import _new, _users
from tests.test_event_studio import NOW, _publish, _seed, sessions  # noqa: F401


class BotTranscript:
    def __init__(self):
        self.sent = []
        self.edits = []

    async def send_message(self, chat_id, text, **options):
        message = SimpleNamespace(message_id=len(self.sent) + 1, chat_id=chat_id, text=text, **options)
        self.sent.append(message)
        return message

    async def edit_message_text(self, text, **options):
        self.edits.append(SimpleNamespace(text=text, **options))


def bind_services(monkeypatch, sessions):
    from datetime import datetime

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return NOW + timedelta(hours=2)

    for module in (broadcast, lobby_card, telegram):
        monkeypatch.setattr(module, "get_session", sessions)
        monkeypatch.setattr(module, "datetime", Clock)
    # The command bridge and the resolver open their own sessions when no
    # caller lends them one, so they belong in the bound set too.
    from handlers import event_studio as studio_panel
    from services import match_resolver

    for module in (studio_panel, match_resolver):
        monkeypatch.setattr(module, "get_session", sessions)
    monkeypatch.setenv("BOT_USERNAME", "CricketTestBot")
    monkeypatch.setenv("EVENT_STUDIO_MULTIPLAYER", "1")
    monkeypatch.setenv("EVENT_STUDIO_MULTIPLAYER_ODI", "1")
    return Clock


def test_shared_group_message_survives_lobby_restart_claim_race_and_expiry(sessions, monkeypatch):
    clock = bind_services(monkeypatch, sessions)
    host_chat = -701
    with sessions() as db:
        event = _new(db, teams=4)
        db.add(User(telegram_id=5000, first_name="Third captain"))
        db.flush()
        entries = _users(db)
        host_tg, guest_tg, third_tg = [u.telegram_id for u in entries]
        event_id = event.id
        db.commit()

    # All aliases enter this same handler, then the owner-bound browser hands
    # franchise buttons in the hosting group to any eligible manager.
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda cls: NOW))
    def host_press(parts):
        return telegram._dispatch(host_tg, host_chat, False, parts, {})

    def control(panel, label):
        return next(button.callback_data.split(":")[1:] for row in panel[1] for button in row if button.text == label)

    browser = host_press(["browser", str(host_tg), "0"])
    assert [button.text for button in browser[1][1]] == ["Previous", "Next"]
    tutorial = host_press(control(browser, "Join Event"))
    menu = host_press(control(tutorial, "Skip"))
    assert [row[0].text for row in menu[1][:3]] == ["Solo", "Play with Friends", "Join Existing Lobby"]
    teams = host_press(control(menu, "Play with Friends"))
    selected = host_press(control(teams, "Select Team"))
    confirm = host_press(control(selected, "Confirm Team"))
    host_press(control(confirm, "Confirm Enrollment"))
    with sessions() as db:
        room = db.scalar(select(StudioCompetition).filter_by(event_id=event_id))
        room_id = room.id
        assert room.join_until == NOW + timedelta(hours=1)
        assert room.message_id is None

    # New service session with no Telegram handler state still posts the card.
    bot = BotTranscript()
    asyncio.run(lobby_card.send_due(bot))
    card = bot.sent[0]
    assert card.chat_id == host_chat and "60m" in card.text
    controls = card.reply_markup.inline_keyboard
    seat = next(button.callback_data.split(":")[1:] for row in controls for button in row
                if (button.callback_data or "").startswith("ec:seat:"))
    invite = next(button for row in controls for button in row if button.text == "Invite Players")
    assert "CricketTestBot" in invite.url
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda cls: NOW + timedelta(minutes=5)))
    asyncio.run(lobby_card.send_due(bot, room_id, host_chat, refresh=True))
    assert len(bot.sent) == 1 and "55m" in bot.edits[-1].text

    barrier = Barrier(2)
    def claim(tg):
        barrier.wait(timeout=10)
        try:
            review = telegram._dispatch(tg, host_chat, False, seat, {})
            telegram._dispatch(tg, host_chat, False, control(review, "Confirm Enrollment"), {})
            return True
        except (studio.Conflict, ValueError):
            return False
    with ThreadPoolExecutor(2) as pool:
        claimed = list(pool.map(claim, (guest_tg, third_tg)))
    assert sum(claimed) == 1
    asyncio.run(lobby_card.send_due(bot))
    assert len(bot.sent) == 1 and bot.edits[-1].message_id == card.message_id
    assert "2/4 human managers" in bot.edits[-1].text
    with sessions() as db:
        room = db.get(StudioCompetition, room_id)
        guest = db.scalar(select(User).where(User.telegram_id == (guest_tg if claimed[0] else third_tg)))
        try:
            play.change_lobby(db, guest, room_id, "start", NOW, chat_id=host_chat, version=room.version)
        except ValueError as error:
            assert "host" in str(error)
        else:
            raise AssertionError("A guest was able to start the lobby")
        db.rollback()
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda cls: NOW + timedelta(hours=1)))
    with sessions() as db:
        play.expire_lobby(db, room_id, clock.utcnow())
        db.commit()
    asyncio.run(lobby_card.send_due(bot))
    assert len(bot.sent) == 1 and bot.edits[-1].message_id == card.message_id
    assert "Tournament started" in bot.edits[-1].text
    with sessions() as db:
        room = db.get(StudioCompetition, room_id)
        assert db.get(StudioLobbyCard, room_id).delivered_version == room.version
        assert sum(part.user_id is None for part in play._entries(db, room)) == 2


def _setup(db, fixture, captains, now, source, *, decision="bat"):
    for user in captains:
        play.setup(db, user, fixture.id, now, action="ready", version=fixture.version)
    host = captains[0]
    play.setup(db, host, fixture.id, now, action="coin", value="heads", version=fixture.version)
    play.setup(db, host, fixture.id, now, action="elect", value=decision, version=fixture.version)
    for user in captains:
        panel = play.setup(db, user, fixture.id, now)
        play.setup(db, user, fixture.id, now, action="xi", value=panel["default_xi"], version=fixture.version)
    play.setup(db, host, fixture.id, now, action="start", version=fixture.version, source=source)


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "decision"), [("solo", "bowl"), ("solo", "bat"), ("multi", "bowl")])
@pytest.mark.parametrize("format", ["T20", "ODI"])
async def test_telegram_keeps_completed_overs_beside_a_fresh_picker(sessions, monkeypatch, mode, decision, format):
    from services import rich_message as rich

    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setattr(broadcast, "OVER_CARD_SECONDS", 0)
    monkeypatch.setattr(cipl_play, "BOT_THINK_DELAY", 0)
    monkeypatch.setattr(rich.config, "RICH_TEXT_ENABLED", False)
    with sessions() as db:
        event = _new(db, format=format)
        host, guest = _users(db)
        chat = -691 if mode == "multi" else host.telegram_id
        room = play.create(db, host, event.id, mode, "team-0", NOW, chat_id=chat if mode == "multi" else None)
        if mode == "multi":
            play.change_lobby(db, guest, room.id, "claim", NOW, team="team-1", chat_id=chat)
        fixture = db.scalar(select(StudioFixture).filter_by(competition_id=room.id))
        captains = (host, guest) if mode == "multi" else (host,)
        now = max(clock.utcnow(), fixture.opens_at)
        _setup(db, fixture, captains, now, "chat", decision=decision)
        fixture_id, bowler_tg, batter_tg = fixture.id, host.telegram_id, guest.telegram_id
        assert cipl_play.is_cipl_state(fixture.state)
        expected_bot_card = cipl_play.bot_bowler_card(fixture.state)[0] if decision == "bat" else None
        db.commit()
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    operations, visible, original_text = [], {}, {}

    class RecordingBot(BotTranscript):
        async def send_message(self, chat_id, text, **options):
            message = await super().send_message(chat_id, text, **options)
            operations.append(("send", message.message_id))
            visible[message.message_id] = message
            original_text[message.message_id] = text
            return message

        async def edit_message_text(self, text, *, message_id, **options):
            operations.append(("edit", message_id))
            visible[message_id].text = text
            visible[message_id].reply_markup = options["reply_markup"]

        async def delete_message(self, chat_id, message_id):
            operations.append(("delete", message_id))
            del visible[message_id]

    bot = RecordingBot()
    context = SimpleNamespace(bot=bot, user_data={})

    def update(user, message=None, callback_data=None):
        return SimpleNamespace(effective_chat=SimpleNamespace(id=chat, type="group" if mode == "multi" else "private"),
                               effective_user=SimpleNamespace(id=user),
                               effective_message=SimpleNamespace(reply_text=AsyncMock()),
                               callback_query=SimpleNamespace(message=message, data=callback_data, answer=AsyncMock()))

    async def pick(message, captain, code):
        prefix = f"ec:pick:{fixture_id}:"
        choice = next(button.callback_data for row in message.reply_markup.inline_keyboard for button in row
                      if button.callback_data and button.callback_data.startswith(prefix)
                      and button.callback_data.split(":")[4] == code)
        turn = update(captain, message, choice)
        await telegram.callback(turn, context)
        turn.effective_message.reply_text.assert_not_called()

    await telegram._show(update(bowler_tg), context, ["fixture", str(fixture_id)])
    intro, picker = bot.sent
    expected = "batting approach" if decision == "bat" else "pick your bowler"
    assert "Playing XI" in intro.text and expected in picker.text.lower()
    assert "Play until" not in picker.text
    manage = telegram._dispatch(bowler_tg, chat, mode == "solo", ["manage", str(fixture_id)], {})
    assert "Play until" in manage[0]
    if decision == "bat":
        assert original_text[picker.message_id] == expected_bot_card
        assert operations[-2:] == [("send", picker.message_id), ("edit", picker.message_id)]
        await pick(picker, bowler_tg, "a")
        while len(bot.sent) == 2:
            assert operations[-1] == ("edit", picker.message_id)
            await pick(picker, bowler_tg, "n")
    else:
        await pick(picker, bowler_tg, "b")
        assert operations[-1] == ("edit", picker.message_id) and "bowling approach" in picker.text.lower()
        await pick(picker, bowler_tg, "p")
        if mode == "multi":
            assert operations[-1] == ("edit", picker.message_id) and "batting approach" in picker.text.lower()
            await pick(picker, batter_tg, "a")
    recap, next_picker = bot.sent[-2:]
    assert "End of Over 1" in recap.text
    assert expected in next_picker.text.lower()
    transition = [("send", recap.message_id), ("delete", picker.message_id), ("send", next_picker.message_id)]
    if decision == "bat":
        assert "hands the ball to" in original_text[next_picker.message_id]
        transition.append(("edit", next_picker.message_id))
    assert operations[-len(transition):] == transition
    assert set(visible) == {intro.message_id, recap.message_id, next_picker.message_id}

    with sessions() as db:
        receipt = db.scalar(select(StudioMatchBroadcast).filter_by(match_id=fixture_id, source="over:1-1", chat_id=chat))
        assert receipt.message_id == recap.message_id and receipt.delivered_at
        assert db.get(StudioMatchPicker, ("competition", fixture_id, chat)).message_id == next_picker.message_id
    await telegram._show(update(bowler_tg), context, ["fixture", str(fixture_id)])
    assert operations[-1] == ("edit", next_picker.message_id)
    assert set(visible) == {intro.message_id, recap.message_id, next_picker.message_id}


def test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart(sessions, monkeypatch):
    from PIL import Image
    from services import card_identity

    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setenv("MINIAPP_NAME", "play")
    monkeypatch.setattr(card_identity, "open_session", sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setattr(play, "token_hex", lambda n: "e" * (2 * n))
    with sessions() as db:
        event = _new(db)
        first, second = _users(db)
        room = play.create(db, first, event.id, "multi", "team-0", NOW, chat_id=-789)
        play.change_lobby(db, second, room.id, "claim", NOW, team="team-1", chat_id=-789)
        fixture = db.scalar(select(StudioFixture).filter_by(competition_id=room.id))
        now = max(NOW, fixture.opens_at)
        _setup(db, fixture, (first, second), now, "chat")
        _, ordinary_intro = cipl_play.match_start_card({**fixture.state, "tournament_name": event.name})
        captains = {"team-0": first, "team-1": second}
        ordinary = None
        innings_break_seen = False
        approach_cards = set()
        for _ in range(180):
            if fixture.status != "in_progress":
                break
            state = fixture.state
            kind = next((name for name, action in picks.PICK_ACTION.items()
                         if action == state["event_next_action"]), "continue")
            user = captains[play._actor(state)] if play._actor(state) else first
            value = cipl_match.eligible_bowlers(state)[0]["roster_id"] if kind == picks.PICK_BOWLER else 2
            if kind == "continue":
                value = 0
            if kind == picks.PICK_BAT_APPROACH and ordinary is None:
                ordinary = deepcopy(state)
                ordinary["batting_approach"] = picks.validate(state, state["event_next_action"], kind, value)
                ordinary["chat_id"] = room.chat_id
                seed = play.cricket.rng_for(fixture.seed, f"delivery:{fixture.step}:{state.get('_rng_tick', 0)}")
                for name in ("_ss", "_edit_action_message", "_clear_final_ball", "_maybe_rain", "_prompt_bowler"):
                    monkeypatch.setattr(cipl_play, name, AsyncMock())
                monkeypatch.setattr(cipl_play, "_cancel_timer", lambda *_: None)
                monkeypatch.setattr(cipl_play, "_live_final_over", lambda *_: False)
                monkeypatch.setattr(cipl_play, "_fire_milestones_async", lambda *_: None)
                monkeypatch.setattr(cipl_play, "_announce_drama_async", lambda *_: None)
                from services import league_records
                monkeypatch.setattr(league_records, "announce", AsyncMock())
                ordinary_posts = AsyncMock()
                monkeypatch.setattr(cipl_play, "_post_tracked", ordinary_posts)
                with match_random.use(seed):
                    asyncio.run(cipl_play._run_over(SimpleNamespace(), fixture.id, ordinary))
                ordinary_card = ordinary_posts.await_args.args[2]
            panel = telegram._match(db, user, fixture.id, now, private=False)
            if kind in (picks.PICK_BAT_APPROACH, picks.PICK_BOWL_APPROACH) and kind not in approach_cards:
                expected_text, expected_buttons, _ = cipl_play.approach_prompt(
                    {**state, "chat_id": 0, "event_game_version": fixture.version},
                    kind == picks.PICK_BAT_APPROACH,
                    lambda label, _: InlineKeyboardButton(label),
                )
                assert expected_text in panel[0]
                assert [button.text for row in panel[1] for button in row] == [
                    button.text for row in expected_buttons for button in row]
                approach_cards.add(kind)
            if fixture.state.get("event_last_over") and play._actor(state):
                assert play.arena(db, user, fixture.id, now)["approach"]["lastOver"]["timeline"] == fixture.state["event_last_over"]["timeline"]
            innings_break_seen |= state["innings"] == 2
            assert panel[0]
            play.action(db, user, fixture.id, fixture.version, kind, value, now, source="chat")
        assert innings_break_seen
        assert approach_cards == {picks.PICK_BAT_APPROACH, picks.PICK_BOWL_APPROACH}
        assert db.get(StudioFixtureResult, fixture.id).kind == "completed"
        fixture_id = fixture.id
        match_end = max(clock.utcnow(), now)
        db.commit()

    monkeypatch.setattr(clock, "utcnow", classmethod(lambda cls: match_end))
    with sessions() as db:
        records = db.scalars(select(StudioMatchBroadcast).filter_by(match_id=fixture_id, match_kind="competition")
                             .order_by(StudioMatchBroadcast.id)).all()
        keys = [row.source for row in records]
        assert keys[0] == "intro" and keys[-2:] == ["result", "summary"]
        assert records[0].payload["text"].startswith(ordinary_intro)
        assert len(set(keys)) == len(keys)
        first_over = next(row for row in records if row.source == "over:1-1")
        assert first_over.payload["text"] == ordinary_card
        assert "COMMENTARY" in first_over.payload["text"] and "CRR" in first_over.payload["text"]
        assert keys.index("innings:1") > max(index for index, key in enumerate(keys) if key.startswith("over:1-"))
        assert "1st Innings" in next(row for row in records if row.source == "innings:1").payload["text"]
        assert any(key.startswith("over:2-") for key in keys)
        fixture = db.get(StudioFixture, fixture_id)
        final = cipl_match.compute_result(fixture.state)
        assert records[-2].payload["text"] == cipl_play._completion_text(
            fixture.state, final, cipl_play.match_result_line(final))
        assert records[-1].payload["summary"] == cipl_play.cipl_summary_payload(dict(fixture.state), final)
        assert len([key for key in keys if key.startswith("over:")]) == len(fixture.state["inn1_approach_log"]) + len(fixture.state["approach_log"])

    media = AsyncMock(return_value=True)
    monkeypatch.setattr("services.event_media_service.fire_event_media", media)
    bot = BotTranscript()

    async def send_photo(chat, photo, *, caption, parse_mode, reply_markup):
        with Image.open(photo) as image:
            assert image.format == "PNG"
            image.verify()
        assert chat == -789 and "Match Summary" in caption and parse_mode == "HTML"
        assert f"startapp=cricket_competition-{fixture_id}_{chat}" in reply_markup.inline_keyboard[0][0].url
        return SimpleNamespace(message_id=1000)

    bot.send_photo = AsyncMock(side_effect=send_photo)
    asyncio.run(broadcast.send_due(bot, "competition", fixture_id, limit=500, cards_only=True))
    transcript = [item.text for item in bot.sent]
    assert any("Playing XI" in text and "Toss" in text for text in transcript)
    assert any("INNINGS BREAK" in text for text in transcript)
    assert "Match Over" in transcript[-1]
    media.assert_not_awaited()
    bot.send_photo.assert_awaited_once()
    count = len(transcript)
    asyncio.run(broadcast.send_due(bot, "competition", fixture_id, limit=500))
    assert len(bot.sent) == count
    assert media.await_count > 0
    bot.send_photo.assert_awaited_once()
    with sessions() as db:
        photo = db.scalar(select(StudioMatchBroadcast).filter_by(
            match_kind="competition", match_id=fixture_id, source="summary"))
        assert photo.message_id == 1000 and photo.delivered_at
    assert bot.edits == []


def test_milestone_media_falls_back_to_text_when_no_clip_is_sent(sessions, monkeypatch):
    """A milestone card keeps its text under ``fallback_text`` (not ``text``,
    which would pull it out of the media pass). When ``fire_event_media`` sends
    nothing — a transient error, or no configured clip that could be posted —
    the media pass still delivers the milestone's own text, so a milestone
    never silently vanishes the way the reporter saw (only the six GIF arrived)."""
    bind_services(monkeypatch, sessions)
    chat = -4242
    with sessions() as db:
        db.add(StudioMatchBroadcast(
            match_kind="competition", match_id=777, source="milestone:1-3:0", chat_id=chat,
            payload={"media": "fifty", "fields": {"player": "Rohit"},
                     "fallback_text": "Fifty for Rohit brings up his half-century."},
            due_at=NOW))
        db.commit()

    media = AsyncMock(return_value=False)
    monkeypatch.setattr("services.event_media_service.fire_event_media", media)
    bot = BotTranscript()
    asyncio.run(broadcast.send_due(bot, "competition", 777, media_only=True, chat_id=chat))

    media.assert_awaited_once()
    assert len(bot.sent) == 1 and "Fifty for Rohit" in bot.sent[0].text
    with sessions() as db:
        row = db.scalar(select(StudioMatchBroadcast).filter_by(match_id=777, source="milestone:1-3:0"))
        assert row.delivered_at and not row.failure


def test_milestone_media_does_not_double_post_when_the_clip_is_sent(sessions, monkeypatch):
    """When the clip (or its configured text) is actually sent, the fallback
    must not fire — no milestone is posted twice."""
    bind_services(monkeypatch, sessions)
    chat = -4243
    with sessions() as db:
        db.add(StudioMatchBroadcast(
            match_kind="competition", match_id=778, source="milestone:1-3:0", chat_id=chat,
            payload={"media": "fifty", "fields": {"player": "Rohit"},
                     "fallback_text": "Fifty for Rohit brings up his half-century."},
            due_at=NOW))
        db.commit()

    media = AsyncMock(return_value=True)
    monkeypatch.setattr("services.event_media_service.fire_event_media", media)
    bot = BotTranscript()
    asyncio.run(broadcast.send_due(bot, "competition", 778, media_only=True, chat_id=chat))

    media.assert_awaited_once()
    assert bot.sent == []
    with sessions() as db:
        row = db.scalar(select(StudioMatchBroadcast).filter_by(match_id=778, source="milestone:1-3:0"))
        assert row.delivered_at and not row.failure


def test_upgrade_makes_a_new_draft_and_preserves_published_revision(sessions):
    with sessions() as db:
        event = _publish(db, _seed(db))
        version = studio.revision(db, event, published=True)
        old_digest = version.digest
        edition = studio.upgraded_edition(db, event, "Season Two", "season-two", "operator")
        new_config = studio.revision(db, edition).config
        assert edition.id != event.id and edition.status == "draft" and edition.published_number is None
        assert version.digest == old_digest and version.config["objective_scope"] == "fixture"
        assert new_config["objective_scope"] == "tournament"
        assert new_config["competition"]["modes"] == ["solo", "multi"]
        assert not new_config["opens_at"] and not new_config["fixtures"]
        assert new_config["teams"] == version.config["teams"]


def test_solo_committed_over_available_after_process_restart(tmp_path):
    import os
    import subprocess
    import sys

    values = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path / 'live-restart.db'}",
              "BOT_TOKEN": "local-transcript-test", "EVENT_STUDIO_MULTIPLAYER": "0",
              **{f"EVENT_STUDIO_{key}": "1" for key in ("PUBLISH", "LIVE", "T20")}}
    for phase in ("_seed_restart", "_launch_after_setup_restart", "_check_restart"):
        subprocess.run([sys.executable, "-c",
                        f"from tests.test_live_event_gameplay_registration import {phase}; {phase}()"],
                       env=values, check=True)


def _seed_restart():
    from datetime import datetime
    from database import init_db, get_session

    init_db()
    current = datetime.utcnow()
    with get_session() as db:
        config = _seed(db)
        config.update(timezone="UTC", opens_at=(current - timedelta(hours=1)).isoformat(),
                      closes_at=(current + timedelta(days=4)).isoformat(), objective_scope="tournament",
                      mode=["tournament_team"], objectives=[])
        event = studio.create(db, "Restart Test Cup", "restart-cup", "tester", studio.generate(studio.normalize(config), "all"))
        studio.publish(db, event, 1, "tester", current)
        db.commit()

    host = 1000
    for alias in ("event", "events", "liveevents", "hotevents"):
        update = SimpleNamespace(effective_chat=SimpleNamespace(id=host, type="private"),
                                 effective_user=SimpleNamespace(id=host),
                                 effective_message=SimpleNamespace(text="/" + alias, reply_text=AsyncMock()))
        bot = BotTranscript()
        asyncio.run(telegram.command(update, SimpleNamespace(args=[], user_data={}, bot=bot)))
        assert len(bot.sent) == 1
        assert bot.sent[0].reply_markup.inline_keyboard[0][0].text == "Join Event"
    def press(*parts):
        return telegram._dispatch(host, host, True, list(map(str, parts)), {})
    def tap(panel, label):
        button = next(button for row in panel[1] for button in row if button.text == label)
        return press(*button.callback_data.split(":")[1:])

    browser = press("browser", host, 0)
    tutorial = tap(browser, "Join Event")
    viewer = tap(tutorial, "Skip")
    assert "Enrollment · Team" in viewer[0]
    selection = tap(viewer, "Select Team")
    preview = tap(selection, "Confirm Team")
    welcome = tap(preview, "Confirm Enrollment")
    dash = tap(welcome, "Tournament Hub")
    assert any(button.text == "Play Next Fixture" for row in dash[1] for button in row)

    with get_session() as db:
        user = _users(db)[0]
        fixture = db.scalar(select(StudioFixture))
        assert fixture.home == "team-0" or fixture.away == "team-0"
        assert len(db.scalars(select(StudioParticipant).where(StudioParticipant.user_id.is_(None))).all()) == 1
        if fixture.state is not None:
            raise AssertionError("Solo registration should leave the fixture awaiting setup")
        play.randbelow = lambda _: 0
        play.setup(db, user, fixture.id, current, action="ready", version=fixture.version)
        play.setup(db, user, fixture.id, current, action="coin", value="heads", version=fixture.version)
        play.setup(db, user, fixture.id, current, action="elect", value="bowl", version=fixture.version)
        panel = play.setup(db, user, fixture.id, current)
        play.setup(db, user, fixture.id, current, action="toggle", value=panel["default_xi"][0],
                   version=fixture.version)
        db.commit()
    bot = BotTranscript()
    asyncio.run(telegram.send_setup_updates(bot, 1))
    assert len(bot.sent) == 1


def _launch_after_setup_restart():
    from datetime import datetime
    from database import get_session

    current = datetime.utcnow()
    with get_session() as db:
        user = _users(db)[0]
        fixture = db.scalar(select(StudioFixture))
        panel = play.setup(db, user, fixture.id, current)
        assert panel["draft_xi"] == panel["default_xi"][:1]
        assert panel["toss"]["decision"] == "bowl"
        receipt = db.scalar(select(StudioMatchPicker).where(StudioMatchPicker.match_kind.in_(play.SETUP_PICKERS)))
        assert receipt.message_id == 1 and receipt.version == fixture.version
        play.setup(db, user, fixture.id, current, action="default", version=fixture.version)
        play.setup(db, user, fixture.id, current, action="start", version=fixture.version, source="chat")
        assert "pick your bowler" in telegram._match(db, user, fixture.id, current, private=True)[0].lower()
        bowler = cipl_match.eligible_bowlers(fixture.state)[0]["roster_id"]
        play.action(db, user, fixture.id, fixture.version, picks.PICK_BOWLER, bowler, current, source="chat")
        assert "bowling approach" in telegram._match(db, user, fixture.id, current, private=True)[0].lower()
        play.action(db, user, fixture.id, fixture.version, picks.PICK_BOWL_APPROACH, 2, current, source="chat")
        assert fixture.state["event_last_over"]["key"] == "1-1"
        db.commit()


def _check_restart():
    import hmac
    import json
    import os
    import time
    from urllib.parse import urlencode

    import admin
    from database import get_session

    media = AsyncMock(return_value=True)
    from services import event_media_service
    event_media_service.fire_event_media = media
    bot = BotTranscript()
    asyncio.run(broadcast.send_due(bot, "competition", 1, cards_only=True))
    for _ in range(2):
        asyncio.run(broadcast.send_due(bot, "competition", 1))
    assert len([message for message in bot.sent if "End of Over 1" in message.text]) == 1
    with get_session() as db:
        fixture = db.get(StudioFixture, 1)
        saved = fixture.state["event_last_over"]
        version = fixture.version

    params = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 1000})}
    key = hmac.digest(b"WebAppData", os.environ["BOT_TOKEN"].encode(), "sha256")
    params["hash"] = hmac.digest(key, "\n".join(f"{k}={v}" for k, v in sorted(params.items())).encode(), "sha256").hex()
    headers = {"Authorization": "tma " + urlencode(params)}
    client = admin.app.test_client()
    route = "/api/webapp/events-hub/fixture-arena/1"
    assert client.post(route, json={}).status_code == 401
    response = client.post(route, headers=headers, json={"type": "switch", "version": version})
    assert response.status_code == 200, response.json
    assert response.json["approach"]["lastOver"]["timeline"] == saved["timeline"]
    assert response.json["officialEvent"]["play_mode"] == "app"
    stale = client.post(route, headers=headers, json={"type": "continue", "version": version})
    assert stale.status_code == 200 and stale.json["stale"] is True
    assert stale.json["officialEvent"]["version"] == response.json["officialEvent"]["version"]
    manage = telegram._dispatch(1000, 1000, True, ["manage", "1"], {})
    resume = next(button for row in manage[1] for button in row if button.text == "Play in chat")
    telegram._dispatch(1000, 1000, True, resume.callback_data.split(":")[1:], {})
    with get_session() as db:
        assert db.get(StudioFixture, 1).state["play_mode"] == "chat"


def test_miniapp_renders_saved_cipl_over_on_mobile_and_desktop():
    from pathlib import Path
    import shutil
    import pytest

    playwright = pytest.importorskip("playwright.sync_api")
    chromium = shutil.which("chromium")
    if not chromium:
        pytest.skip("Chromium unavailable")
    script = Path(__file__).resolve().parents[1] / "static" / "cricket" / "approach.js"
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=chromium, headless=True,
                                          args=["--no-sandbox", "--disable-dev-shm-usage"])
        for width in (375, 1200):
            page = browser.new_page(viewport={"width": width, "height": 850})
            page.set_content('<main><div id="over-playback" class="hidden"></div></main>')
            page.add_script_tag(content="const matchState = {ballFormat: 'T20', approach: {}};")
            page.add_script_tag(path=script)
            payload = {"innings": 1, "overNo": 7, "runs": 8, "wickets": 1, "timeline": ["0", "W", "6", "0", "1", "1"],
                       "score": "48/2", "overs": "7.0", "batting": "Harbour", "currentRunRate": 48 / 7,
                       "projected": 150, "bowler": "Amara", "bowlerFigures": "1/14 (2)",
                       "batters": [{"name": "Luis", "runs": 19, "balls": 13}]}
            page.evaluate("(payload) => renderOverSummary(payload)", payload)
            assert page.get_by_text("End of over 7").is_visible()
            assert page.get_by_text("Harbour 48/2 (7.0) · CRR 6.86 · Projected 150").is_visible()
            assert page.get_by_text("Luis · 19 (13b)").is_visible()
            payload.update(innings=2, projected=None, chase={"runs_required": 23, "balls_remaining": 18, "rrr": 23 / 3},
                           comparison={"stage": 7, "inn1": {"runs": 45, "wkts": 1}, "inn2": {"runs": 48, "wkts": 2}})
            page.evaluate("(payload) => renderOverSummary(payload)", payload)
            assert page.get_by_text("Need 23 off 18 · RRR 7.67").is_visible()
            assert page.get_by_text("45/1 vs 48/2", exact=False).is_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.close()
        browser.close()


# ════════════════════════════════════════════════════════════════════
# The CIPL commands, with no fixture id typed
# ════════════════════════════════════════════════════════════════════

def _live_fixture(db, clock, *, mode="solo", chat=None, decision="bowl"):
    """A Live Event fixture in progress and played in the chat."""
    event = _new(db)
    host, guest = _users(db)
    room = play.create(db, host, event.id, mode, "team-0", NOW,
                       chat_id=chat if mode == "multi" else None)
    if mode == "multi":
        play.change_lobby(db, guest, room.id, "claim", NOW, team="team-1", chat_id=chat)
    fixture = db.scalar(select(StudioFixture).filter_by(competition_id=room.id))
    captains = (host, guest) if mode == "multi" else (host,)
    now = max(clock.utcnow(), fixture.opens_at)
    _setup(db, fixture, captains, now, "chat", decision=decision)
    db.commit()
    return fixture, host, guest, now


class CommandBot(BotTranscript):
    """Records what each command did to the chat, like the picker test does."""

    def __init__(self):
        super().__init__()
        self.operations = []
        self.visible = {}

    async def send_message(self, chat_id, text, **options):
        message = await super().send_message(chat_id, text, **options)
        self.operations.append(("send", message.message_id))
        self.visible[message.message_id] = message
        return message

    async def edit_message_text(self, text, *, message_id, **options):
        self.operations.append(("edit", message_id))
        self.visible[message_id].text = text
        self.visible[message_id].reply_markup = options.get("reply_markup")

    async def delete_message(self, chat_id, message_id):
        self.operations.append(("delete", message_id))
        self.visible.pop(message_id, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("shared", [False, True])
async def test_fixture_setup_updates_both_telegram_messages_after_app_actions_and_restart(sessions, monkeypatch, shared):
    from handlers import challenge
    from services import event_studio_worker, match_broadcast, rich_message as rich

    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setattr(rich.config, "RICH_TEXT_ENABLED", False)
    monkeypatch.setattr(match_broadcast, "COIN_TOSS_FRAME_DELAY", 0)
    with sessions() as db:
        event = _new(db)
        event.command_id = "CUP"
        db.flush()
        host, guest = _users(db)
        host.username, guest.username = "Shanks", "Humogoat"
        group = -701 if shared else None
        room = play.create(db, host, event.id, "multi", "team-0", NOW, chat_id=group)
        play.change_lobby(db, guest, room.id, "claim", NOW, team="team-1", invite=room.invite)
        fixture = db.scalar(select(StudioFixture))
        fixture_id, host_id, guest_id = fixture.id, host.id, guest.id
        command = fixture.telegram_command
        host_tg, guest_tg = host.telegram_id, guest.telegram_id
        now = max(clock.utcnow(), fixture.opens_at)
        db.commit()
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))
    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[])

    def update(tg, message=None, data=None):
        return SimpleNamespace(
            effective_chat=SimpleNamespace(id=group or tg, type="group" if shared else "private"),
            effective_user=SimpleNamespace(id=tg),
            effective_message=SimpleNamespace(reply_text=AsyncMock()),
            callback_query=SimpleNamespace(message=message, data=data, answer=AsyncMock()) if data else None)

    def control(message, verb):
        return next(button.callback_data for row in message.reply_markup.inline_keyboard for button in row
                    if button.callback_data.split(":")[4:5] == [verb])

    def app(user_id, action=None, *, version=None, value=None):
        with sessions() as db:
            state = play.setup(db, db.get(User, user_id), fixture_id, now, action=action,
                               version=version, value=value)
            db.commit()
            return state

    def blocks(user_id, telegram_id):
        return telegram._setup_panel(app(user_id), owner=telegram_id)[2]

    launch = update(host_tg)
    launch.effective_message.text = f"/{command}"
    assert await telegram.route_dynamic_command(launch, context, command)
    assert len(bot.sent) == 2
    first, second = sorted(bot.sent, key=lambda m: "Waiting for the guest" not in m.text)
    assert first.chat_id == (group or host_tg) and second.chat_id == (group or guest_tg)
    assert all("@Shanks" in m.text and "@Humogoat" in m.text for m in bot.sent)
    assert {"table", "pullquote"} <= {block["type"] for block in blocks(guest_id, guest_tg)}
    assert app(host_id)["ready"] and not app(host_id)["all_ready"]
    guest_ready = control(second, "ready")
    if shared:
        wrong_captain = update(host_tg, second, guest_ready)
        await telegram.callback(wrong_captain, context)
        assert not app(guest_id)["ready"]
    app(guest_id, "ready")
    # A replacement worker only has the database and bot. No Telegram user_data
    # or in-memory delivery lock from the request survives.
    telegram._setup_locks.clear()
    context.user_data = {}
    await event_studio_worker._refresh_setups(context)
    assert len(bot.sent) == 2
    assert {item[1] for item in bot.operations[-2:]} == {first.message_id, second.message_id}
    coin = control(second, "coin")
    assert "Fixed by the tournament fixture" in second.text and "call the coin" in second.text
    stale_ready = update(guest_tg, second, guest_ready)
    await telegram.callback(stale_ready, context)
    stale_ready.effective_message.reply_text.assert_not_called()
    assert app(host_id)["toss"] is None
    await telegram.callback(update(guest_tg, second, coin), context)
    assert app(guest_id)["toss"]["coin"] == "heads"
    assert "The coin lands on <b>HEADS</b>" in second.text
    stale_coin = update(guest_tg, second, coin.replace(":heads:", ":tails:"))
    await telegram.callback(stale_coin, context)
    stale_coin.effective_message.reply_text.assert_not_called()
    assert app(guest_id)["toss"]["coin"] == "heads"
    elected = app(guest_id, "elect", version=app(guest_id)["version"], value="bat")
    await event_studio_worker._refresh_setups(context)
    assert "The battle is set!" in first.text
    await telegram.callback(update(host_tg, first, control(first, "select")), context)
    assert "1 Wicket Keeper" in first.text and "Selection order becomes batting order" in first.text
    selected = update(host_tg)
    selected.effective_message.text = "2 1"
    selected.effective_message.reply_to_message = first
    await challenge.challenge_xi_quickselect(selected, context)
    original_squad = [card["roster_id"] for card in app(host_id)["team"]["squad"]]
    assert app(host_id)["draft_xi"] == original_squad[:2][::-1]
    assert "2/11" in first.text
    lineup_blocks = blocks(host_id, host_tg)
    assert any(block["type"] == "list" and all(item["has_checkbox"] for item in block["items"])
               for block in lineup_blocks)
    assert any(block["type"] == "table" for block in lineup_blocks)
    app(host_id, "default", version=app(host_id)["version"])
    app(guest_id, "default", version=elected["version"])
    await event_studio_worker._refresh_setups(context)
    assert all("MATCH READY!" in m.text for m in (first, second))
    assert {"table", "pullquote"} <= {block["type"] for block in blocks(host_id, host_tg)}
    starting_xi = app(host_id)["confirmed_xi"]
    context.args = ["2", "1"]
    await challenge.challenge_change_handler(update(host_tg), context)
    assert app(host_id)["confirmed_xi"][:2] == starting_xi[:2][::-1]
    app(guest_id, "start", version=app(guest_id)["version"])
    await event_studio_worker._refresh_setups(context)
    assert all("Match in progress" in m.text for m in (first, second))
    stale_launch = update(guest_tg, second, guest_ready)
    await telegram.callback(stale_launch, context)
    stale_launch.effective_message.reply_text.assert_not_called()
    assert len(bot.sent) > 2 and app(host_id)["status"] == "in_progress"


def _command(user, chat, *, args=(), private=True):
    replies = []

    async def reply_text(text, **_options):
        replies.append(text)
        return SimpleNamespace(message_id=-len(replies))

    message = SimpleNamespace(reply_text=reply_text, text="/rcl")
    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=chat, type="private" if private else "group"),
        effective_user=SimpleNamespace(id=user),
        effective_message=message, message=message,
        callback_query=None)
    return update, replies, list(args)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["solo", "multi"])
async def test_bare_rcl_re_presents_the_live_fixture_without_a_second_card(
        sessions, monkeypatch, mode):
    """The whole point: /rcl with no id finds the official fixture.

    And it must re-present by editing the one tracked picker — a resume that
    sends a second card breaks the single-picker invariant that
    StudioMatchPicker exists to hold.
    """
    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setattr(broadcast, "OVER_CARD_SECONDS", 0)
    monkeypatch.setattr(cipl_play, "BOT_THINK_DELAY", 0)
    chat = -691 if mode == "multi" else 1000
    with sessions() as db:
        fixture, host, _guest, now = _live_fixture(db, clock, mode=mode, chat=chat)
        fixture_id, host_tg = fixture.id, host.telegram_id
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={},
                              args=[], chat_data={})

    # First /rcl: nothing has been posted yet, so the intro and picker arrive.
    update, replies, context.args = _command(host_tg, chat, private=mode == "solo")
    await cipl_play.rcl_handler(update, context)
    assert replies == [], replies
    assert bot.sent, "the fixture was not presented at all"
    picker = bot.sent[-1]
    sent_before = len(bot.sent)

    # Second /rcl: the same picker is edited, not replaced.
    update, replies, context.args = _command(host_tg, chat, private=mode == "solo")
    await cipl_play.rcl_handler(update, context)
    assert replies == []
    assert len(bot.sent) == sent_before, "a second /rcl sent another card"
    assert bot.operations[-1] == ("edit", picker.message_id)

    with sessions() as db:
        rows = db.scalars(select(StudioMatchPicker).filter_by(
            match_kind="competition", match_id=fixture_id)).all()
        assert len(rows) == 1 and rows[0].message_id == picker.message_id


@pytest.mark.asyncio
async def test_bare_rcl_on_a_paused_fixture_points_at_continue(sessions, monkeypatch):
    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    with sessions() as db:
        fixture, host, _guest, now = _live_fixture(db, clock)
        play.action(db, host, fixture.id, fixture.version, "pause", None, now, source="chat")
        db.commit()
        host_tg = host.telegram_id
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})
    update, replies, context.args = _command(host_tg, 1000)
    await cipl_play.rcl_handler(update, context)

    from handlers.event_studio import PAUSED_TEXT
    assert replies == [PAUSED_TEXT]
    assert bot.sent == []


@pytest.mark.asyncio
async def test_bare_impact_opens_the_official_picker_for_the_right_captain(
        sessions, monkeypatch):
    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    with sessions() as db:
        fixture, host, stranger, now = _live_fixture(db, clock)
        impact = bool(fixture.state.get("event_impact"))
        host_tg, stranger_tg = host.telegram_id, stranger.telegram_id
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})

    update, replies, context.args = _command(host_tg, 1000)
    await cipl_play.impact_handler(update, context)
    answer = " ".join(replies) + " ".join(m.text for m in bot.sent)
    # Either the picker or the real "unavailable at this stage" reason — never
    # the ordinary path's "No live over-by-over match in this chat."
    assert "No live over-by-over match" not in answer
    if impact:
        assert "comes off" in answer.lower() or "Impact Player" in answer

    # Someone with no fixture still gets the ordinary message.
    update, replies, context.args = _command(stranger_tg, 1000)
    await cipl_play.impact_handler(update, context)
    assert replies == ["No live over-by-over match in this chat."]


@pytest.mark.asyncio
async def test_bare_managebatting_reaches_the_official_batting_menu(sessions, monkeypatch):
    import database
    from handlers import live_batting as manage

    clock = bind_services(monkeypatch, sessions)
    # _find_match imports its session from `database` at call time, so the
    # ordinary-match lookup it runs before the Live Event fallback has to see
    # the test schema (Base.metadata.create_all built `matches` there too).
    monkeypatch.setattr(database, "get_session", sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    with sessions() as db:
        fixture, host, stranger, now = _live_fixture(db, clock, decision="bat")
        batting_side = fixture.state["bat_team_id"]
        host_tg, stranger_tg = host.telegram_id, stranger.telegram_id
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})

    update, replies, context.args = _command(host_tg, 1000)
    await manage.manage_handler(update, context)
    answer = " ".join(replies) + " ".join(m.text for m in bot.sent)
    assert "No live batting innings found" not in answer
    if batting_side == "team-0":
        assert "batting" in answer.lower()

    # Someone with no fixture: the bridge declines, so /managebatting falls
    # through to the ordinary Match path untouched. Asserted at the bridge
    # rather than through manage_handler, whose own lookup imports its session
    # from `database` and so would query the real application tables.
    from handlers.event_studio import handle_match_command

    update, _replies, context.args = _command(stranger_tg, 1000)
    assert await handle_match_command(update, context, "bat", auto=True) is False


@pytest.mark.asyncio
async def test_an_ordinary_match_in_the_chat_still_wins(sessions, monkeypatch):
    """Precedence: the chat's own match is resumed, the fixture is left alone."""
    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    with sessions() as db:
        fixture, host, _guest, now = _live_fixture(db, clock)
        fixture_id, host_tg, version = fixture.id, host.telegram_id, fixture.version
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    resumed = []

    async def found_in_chat(context, cid):
        return 4242, {"mode": "cipl_approach", "chat_id": cid,
                      "bat_user_tg": host_tg, "bowl_user_tg": None,
                      "bat_team_name": "Alpha"}

    monkeypatch.setattr(cipl_play, "_find_cipl_match_in_chat", found_in_chat)
    monkeypatch.setattr(cipl_play, "_gs", AsyncMock(side_effect=lambda ctx, mid: {
        "mode": "cipl_approach", "chat_id": 1000, "bat_user_tg": host_tg,
        "bowl_user_tg": None, "bat_team_name": "Alpha"}))
    monkeypatch.setattr(cipl_play, "_super_over_active", lambda ctx, mid: False)

    async def cipl_resume(context, mid, state=None, **_kw):
        resumed.append(mid)
        return True

    monkeypatch.setattr(cipl_play, "cipl_resume", cipl_resume)

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})
    update, _replies, context.args = _command(host_tg, 1000)
    await cipl_play.rcl_handler(update, context)

    assert resumed == [4242], "the in-chat match must win"
    assert bot.sent == [], "the Live Event fixture must not be presented"
    with sessions() as db:
        assert db.get(StudioFixture, fixture_id).version == version


@pytest.mark.asyncio
async def test_bare_pause_and_continue_round_trip_a_fixture(sessions, monkeypatch):
    """/pause parks the fixture; /continue picks it up — neither needs an id.

    A Live Event never enters SavedMatch: it parks itself with
    state["event_paused"], which is why /continue has to ask the bridge rather
    than only its saved-match list.
    """
    import database
    from handlers import cipl_pause

    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(database, "get_session", sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setattr(broadcast, "OVER_CARD_SECONDS", 0)
    monkeypatch.setattr(cipl_play, "BOT_THINK_DELAY", 0)
    with sessions() as db:
        fixture, host, _guest, now = _live_fixture(db, clock)
        fixture_id, host_tg = fixture.id, host.telegram_id
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})

    update, _replies, context.args = _command(host_tg, 1000)
    await cipl_pause.pause_handler(update, context)
    with sessions() as db:
        assert db.get(StudioFixture, fixture_id).state["event_paused"] is True

    update, _replies, context.args = _command(host_tg, 1000)
    await cipl_pause.continue_handler(update, context)
    with sessions() as db:
        assert not db.get(StudioFixture, fixture_id).state.get("event_paused")


@pytest.mark.asyncio
async def test_bare_playapp_and_playchat_move_the_fixture_surface(sessions, monkeypatch):
    """/playapp on a tournament fixture used to be impossible, twice over.

    match_command never mapped "app" to a screen, and `action` took the new
    surface from `source`, which the Telegram path always sets to "chat".
    """
    import database
    from handlers import cipl_pause

    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(database, "get_session", sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setattr(broadcast, "OVER_CARD_SECONDS", 0)
    monkeypatch.setattr(cipl_play, "BOT_THINK_DELAY", 0)
    with sessions() as db:
        fixture, host, _guest, now = _live_fixture(db, clock)
        fixture_id, host_tg = fixture.id, host.telegram_id
        assert fixture.state["play_mode"] == "chat"
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})

    update, replies, context.args = _command(host_tg, 1000)
    await cipl_pause.playapp_handler(update, context)
    assert "no longer available" not in " ".join(replies).lower()
    with sessions() as db:
        assert db.get(StudioFixture, fixture_id).state["play_mode"] == "app"

    update, _replies, context.args = _command(host_tg, 1000)
    await cipl_pause.playchat_handler(update, context)
    with sessions() as db:
        assert db.get(StudioFixture, fixture_id).state["play_mode"] == "chat"


@pytest.mark.asyncio
async def test_app_opens_on_the_live_fixture(sessions, monkeypatch):
    import database
    from handlers import app as app_command

    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(database, "get_session", sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setenv("WEBAPP_URL", "https://example.test/webapp")
    with sessions() as db:
        fixture, host, stranger, now = _live_fixture(db, clock)
        fixture_id, host_tg, stranger_tg = fixture.id, host.telegram_id, stranger.telegram_id
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})

    update, replies, context.args = _command(host_tg, host_tg)
    await app_command.app_handler(update, context)
    assert replies and "match is live" in replies[0].lower()

    # No fixture: the ordinary Mini App home, unchanged.
    update, replies, context.args = _command(stranger_tg, stranger_tg)
    await app_command.app_handler(update, context)
    assert replies and "match is live" not in replies[0].lower()


@pytest.mark.asyncio
async def test_concussion_explains_itself_instead_of_denying_the_match(
        sessions, monkeypatch):
    import database

    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(database, "get_session", sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    with sessions() as db:
        _fixture, host, _guest, now = _live_fixture(db, clock)
        host_tg = host.telegram_id
    monkeypatch.setattr(clock, "utcnow", classmethod(lambda _: now))

    bot = CommandBot()
    context = SimpleNamespace(bot=bot, user_data={}, bot_data={}, args=[], chat_data={})
    update, replies, context.args = _command(host_tg, 1000)
    await cipl_play.concussion_handler(update, context)

    assert replies == ["Concussion substitutes are applied automatically in "
                       "official Live Event fixtures."]


def test_handover_names_the_real_reason_for_a_live_event():
    from services import match_handover

    with pytest.raises(ValueError, match="registered managers"):
        match_handover._validate(None, {"mode": "cipl_approach", "official_event": True},
                                 1, 2)


@pytest.mark.asyncio
async def test_over_media_is_delivered_in_the_same_turn_as_its_over(sessions, monkeypatch):
    """Boundary, wicket and milestone media must not wait for the background worker.

    They were captured correctly but never reserved: present_picker asked for
    cards only, and a media row carries no text. That left them to a 20-second
    global sweep, replayed as a burst that fire_event_media's anti-spam window
    then swallowed — so in the chat they simply never arrived.

    The rows are enqueued directly rather than hoped for out of a simulated
    over: whether an over yields a boundary is not reproducible, because the
    drama layer (services/match_drama) draws from the global ``random`` module
    rather than ``engine.match_random``. What is under test here is the delivery
    turn, and these are exactly the rows ``broadcast.over`` captures.
    """
    clock = bind_services(monkeypatch, sessions)
    monkeypatch.setattr(play, "randbelow", lambda _: 0)
    monkeypatch.setattr(broadcast, "OVER_CARD_SECONDS", 0)
    monkeypatch.setattr(cipl_play, "BOT_THINK_DELAY", 0)

    fired = []

    async def fire_event_media(_ctx, chat, key, fields=None, cooldown=True):
        fired.append((chat, key))
        return True

    monkeypatch.setattr("services.event_media_service.fire_event_media", fire_event_media)

    chat = 1000
    with sessions() as db:
        fixture, _host, _guest, now = _live_fixture(db, clock, decision="bowl")
        fixture_id, version = fixture.id, fixture.version
        state = deepcopy(fixture.state)
        # One over's worth of outbox rows, in capture order.
        state["_event_broadcasts"] = [
            ("over:1-1", {"text": "End of Over 1", "legacy": True}),
            ("media:1-1:0", {"media": "four", "fields": {"player": "A1"}}),
            ("media:1-1:3", {"media": "wicket", "fields": {"player": "A2"}}),
            ("milestone:1-1:0", {"media": "fifty", "fields": {"player": "A1"}}),
        ]
        broadcast.enqueue(db, "competition", fixture_id, state, [chat], now)
        db.commit()
        picker = broadcast.MatchPicker.from_state(
            "competition", fixture_id, version, fixture.state, False)

    def pending():
        with sessions() as db:
            return sorted(
                row.source for row in db.scalars(select(StudioMatchBroadcast).filter_by(
                    match_kind="competition", match_id=fixture_id, chat_id=chat))
                if "media" in (row.payload or {}) and not (row.payload or {}).get("text")
                and not row.delivered_at and not row.failure)

    assert pending() == ["media:1-1:0", "media:1-1:3", "milestone:1-1:0"]

    bot = CommandBot()
    await broadcast.present_picker(bot, chat, picker, "pick a bowler", [], None)

    assert pending() == [], "media was left for the background worker"
    assert [key for _chat, key in fired] == ["four", "wicket", "fifty"]
