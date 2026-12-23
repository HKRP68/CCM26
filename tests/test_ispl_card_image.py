"""The ISPL street scoreboard: what it shows, when it is sent, how it fails."""

import asyncio
import io
import json
import time

import pytest
from PIL import Image
from telegram.error import BadRequest, TimedOut

import handlers.cipl_play as cp
from services import cipl_match, config_service, ispl_card_image as card, ispl_rules
from services import rich_message as R
from services.cipl_picks import (
    PICK_BAT_APPROACH, PICK_BATTING_PP, PICK_BOWL_APPROACH, PICK_BOWLER,
    PICK_F50_BOWLER, PICK_F50_OVER, PICK_TAPE_OVER)
from tests.test_bot_match_flow import _make_xi

BAT, BOWL, MID = 7, 8, 77


class Bot:
    """Records what would reach Telegram; ``refuse`` rejects pictures."""

    def __init__(self):
        self.calls, self.refuse, self.deleted, self._id = [], None, [], 100

    async def _post(self, endpoint, payload):
        blocks = payload["rich_message"].get("blocks") or []
        if self.refuse and any(b.get("type") == "photo" for b in blocks):
            raise self.refuse
        self.calls.append((endpoint, blocks, payload))
        self._id += endpoint == "sendRichMessage"
        return {"message_id": self._id, "date": 1, "chat": {"id": 1, "type": "group"}}

    async def send_message(self, chat_id, text=None, **kw):
        from types import SimpleNamespace
        self.calls.append(("sendMessage", None, {"text": text, **kw}))
        self._id += 1
        return SimpleNamespace(message_id=self._id)

    async def edit_message_text(self, text, **kw):
        self.calls.append(("editText", None, {"text": text, **kw}))

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)


def picture(call):
    """The decoded view of a call's picture, or None."""
    for block in call[1] or []:
        if block.get("type") == "photo":
            url = block["photo"]["media"]
            assert url.startswith("https://play.example/ispl-card/") and url.endswith(".jpg")
            return card.decode(url.rsplit("/", 1)[1][:-4])
    return None


@pytest.fixture
def match(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setenv("WEBAPP_URL", "https://play.example/webapp")
    monkeypatch.setattr(config_service, "get_ispl_graphic_card", lambda: True)
    monkeypatch.setattr(card, "_paused_until", 0.0)
    monkeypatch.setattr(cp, "_miniapp_row", lambda s: None)
    monkeypatch.setattr(cp, "_arm_timer", lambda *a: None)
    monkeypatch.setattr(cp, "_cancel_timer", lambda *a: None)
    monkeypatch.setattr(cp, "BOT_THINK_DELAY", 0)
    R.reset_support_latch()
    store = {"next": None}

    async def _ss(ctx, mid, state, next_action=None, last_prompt_msg_id=None):
        store["state"] = state
        store["next"] = next_action or store["next"]

    async def _gs(ctx, mid):
        return store["state"]

    async def _next(ctx, mid):
        return store["next"]

    monkeypatch.setattr(cp, "_ss", _ss)
    monkeypatch.setattr(cp, "_gs", _gs)
    monkeypatch.setattr(cp, "_get_next_action", _next)
    from types import SimpleNamespace
    store["bot"] = Bot()
    store["ctx"] = SimpleNamespace(bot=store["bot"], job_queue=None, bot_data={})
    state = cipl_match.build_cipl_state(
        match_id=MID, overs=10, bat_user_id=BAT, bowl_user_id=BOWL, bat_user_tg=BAT,
        bowl_user_tg=BOWL, bat_xi=_make_xi(80, 0), bowl_xi=_make_xi(78, 5000),
        bat_team_name="Mumbai Gullies", bowl_team_name="Chennai Streets",
        chat_id=1, pitch_type="Hard", ispl=True)
    state["user_names"] = {str(BAT): "Rahul", str(BOWL): "Dev"}
    store["state"] = state
    return store


def pick(store, kind, value):
    actor = BAT if kind in (PICK_F50_OVER, PICK_F50_BOWLER, PICK_BATTING_PP,
                            PICK_BAT_APPROACH) else BOWL
    ok, err = asyncio.run(cp.submit_pick(store["ctx"], MID, actor, kind, value))
    assert ok, err


def bowl_an_over(state):
    """Play one over in the engine, without the chat around it."""
    state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
    state["bowling_approach"], state["batting_approach"] = "balanced", "balanced"
    cipl_match.simulate_over(state)


def test_each_street_call_and_its_over_get_their_own_banner(match):
    bot, seen = match["bot"], []
    match["state"]["current_over"] = 3
    asyncio.run(cp._prompt_bowler(match["ctx"], MID, match["state"]))
    pick(match, PICK_BOWLER, cipl_match.eligible_bowlers(match["state"])[0]["roster_id"])
    pick(match, PICK_TAPE_OVER, 1)
    pick(match, PICK_BOWL_APPROACH, 1)
    pick(match, PICK_BATTING_PP, 1)
    for call in bot.calls:
        view = picture(call)
        assert view, call
        seen.append((view["k"], view["q"], view["p"]))
        assert card.render(view).height == card.HEIGHT + (card.BANNER if view["k"] else 0)
    assert seen == [(None, False, False), (card.TAPE, True, False), (card.TAPE, False, False),
                    (card.BAT_PP, True, False), (card.TAPE, False, True)]


def test_fifty50_question_and_over_show_the_target(match):
    match["state"]["current_over"] = 6
    asyncio.run(cp._prompt_bowler(match["ctx"], MID, match["state"]))
    view = picture(match["bot"].calls[-1])
    assert (view["k"], view["q"]) == (card.FIFTY, True)
    pick(match, PICK_F50_OVER, 7)
    assert picture(match["bot"].calls[-1])["q"] is True
    state = match["state"]
    state["fifty50"].update(target=19)
    state["current_over"] = 7
    view = card.view_from_state(state)
    assert (view["k"], view["q"], view["t"]) == (card.FIFTY, False, 19)


@pytest.mark.parametrize("runs,passed,swing", [(21, True, 10), (13, False, -6), (1, False, 0)])
def test_fifty50_verdict_shows_the_sum_the_rules_gave(match, runs, passed, swing):
    state = match["state"]
    state["current_over"] = 8
    state["over_runs"], state["last_over_timeline"] = [8, runs + swing], ["1"] * 6
    state["fifty50"] = {"over": 7, "target": 16, "resolved": True, "over_runs": runs,
                        "met": ispl_rules.fifty50_target_met(runs, 16),
                        "adjustment": ispl_rules.fifty50_adjustment(runs, 16)}
    view = card.view_from_state(state)
    assert view["k"] == card.RESULT and view["f"] == [passed, runs, swing]
    assert view["lr"] == runs       # matches the balls, not the swung total
    assert card.render(view).height == card.HEIGHT + card.RESULT_BANNER
    # Later calls take the banner; the verdict stays on as a strip.
    asked = card.view_from_state(state, ask=card.TAPE)
    assert asked["k"] == card.TAPE and asked["f"] == view["f"]
    card.render(asked)
    state["tape_overs"] = [8]
    assert card.view_from_state(state)["k"] == card.TAPE
    state["tape_overs"], state["current_over"] = [], 9
    assert card.view_from_state(state)["k"] is None and "f" not in card.view_from_state(state)


def test_the_engine_result_reaches_the_next_bowler_card(match):
    state = match["state"]
    state["current_over"] = 7
    state["fifty50"] = {"over": 7, "target": 16, "forced": True, "resolved": False}
    bowl_an_over(state)
    f50 = state["fifty50"]
    assert f50["resolved"]
    asyncio.run(cp._prompt_bowler(match["ctx"], MID, state))
    view = picture(match["bot"].calls[-1])
    assert view["k"] == card.RESULT
    assert view["f"] == [f50["met"], f50["over_runs"], f50["adjustment"]]


def test_picture_holds_still_while_the_captains_choose(match):
    state = match["state"]
    bowl_an_over(state)
    first = cp._ispl_picture_url(state)
    state["current_bowler"] = cipl_match.eligible_bowlers(state)[1]
    state["bowling_approach"] = "balanced"
    assert cp._ispl_picture_url(state) == first


def test_card_keeps_the_prompt_mention_buttons_and_full_figures(match):
    state = match["state"]
    bowl_an_over(state)
    state["current_bowler"] = cipl_match.eligible_bowlers(state)[1]
    asyncio.run(cp._prompt_bat_approach(match["ctx"], MID, state))
    endpoint, blocks, payload = match["bot"].calls[-1]
    assert [b["type"] for b in blocks[:2]] == ["photo", "details"]
    assert any(b["type"] == "table" for b in blocks[1]["blocks"])
    assert not any(b["type"] in ("table", "heading") for b in blocks)
    assert f"tg://user?id={BAT}" in json.dumps(blocks)
    assert "cipl_batapp_" in str(payload["reply_markup"])


def test_the_question_text_still_tags_the_captain(match):
    state = match["state"]
    state["current_over"] = 3
    state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
    asyncio.run(cp._prompt_tape_over(match["ctx"], MID, state, fresh=True))
    blocks = json.dumps(match["bot"].calls[-1][1])
    assert f"tg://user?id={BOWL}" in blocks and "TAPE-BALL OVER?" in blocks


@pytest.mark.parametrize("asked", ["bowler", "tape"])
def test_a_refused_picture_becomes_the_full_text_card(match, asked):
    state, bot = match["state"], match["bot"]
    bot.refuse = BadRequest("Wrong file identifier/HTTP URL specified")
    if asked == "bowler":
        bowl_an_over(state)
        asyncio.run(cp._prompt_bowler(match["ctx"], MID, state))
        expected = cipl_match.format_score(state)
    else:
        state["current_over"] = 3
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        asyncio.run(cp._prompt_tape_over(match["ctx"], MID, state, fresh=True))
        expected = "TAPE-BALL OVER?"
    delivered = [c for c in bot.calls if not c[1]]
    assert len(delivered) == 1 and expected in str(delivered[0][2])
    assert cp._ispl_picture_url(state) is None      # paused, so no second refusal
    card._paused_until = time.monotonic() - 1
    assert cp._ispl_picture_url(state)


def test_a_slow_picture_is_not_tried_again_straight_away(match):
    match["bot"].refuse = TimedOut()
    asyncio.run(cp._prompt_bowler(match["ctx"], MID, match["state"]))
    assert cp._ispl_picture_url(match["state"]) is None


def test_a_vanished_message_does_not_blame_the_picture(match):
    match["state"]["action_msg_id"] = 5
    payload = {"rich_message": {"blocks": [
        {"type": "photo", "photo": {"media": cp._ispl_picture_url(match["state"])}}]}}
    R._note_card_picture(payload, BadRequest("Message to edit not found"))
    assert cp._ispl_picture_url(match["state"])


def test_a_picture_card_that_cannot_become_text_is_replaced(match):
    state, bot = match["state"], match["bot"]
    state.update(action_msg_id=5, over_msg_ids=[5])

    async def no_text(text, **kw):
        raise BadRequest("There is no text in the message to edit")
    bot.edit_message_text = no_text
    bot.refuse = BadRequest("Wrong file identifier/HTTP URL specified")
    asyncio.run(cp._edit_action_message(match["ctx"], state, "hello", [],
                                        blocks=cp._approach_card_blocks(state)))
    assert bot.deleted == [5]
    assert state["action_msg_id"] != 5 and state["over_msg_ids"] == [state["action_msg_id"]]


@pytest.mark.parametrize("why", ["switch", "not ispl", "no address"])
def test_ordinary_card_when_the_picture_does_not_apply(match, monkeypatch, why):
    state = match["state"]
    if why == "switch":
        monkeypatch.setattr(config_service, "get_ispl_graphic_card", lambda: False)
    elif why == "no address":
        monkeypatch.delenv("WEBAPP_URL")
    else:
        monkeypatch.setattr(ispl_rules, "is_ispl", lambda s: False)
    blocks = cp._approach_card_blocks(state)
    assert not any(b["type"] == "photo" for b in blocks)
    assert blocks[0]["type"] == "heading"
    assert cp._ispl_ask_blocks(state, "text", cp.A_PICK_TAPE_OVER) is None


def test_every_over_of_a_match_draws(match):
    state, urls = match["state"], []
    for innings in (1, 2):
        while not cipl_match.is_innings_over(state):
            url = cp._ispl_picture_url(state)
            urls.append(url)
            data = card.jpeg_for(url.rsplit("/", 1)[1][:-4])
            assert Image.open(io.BytesIO(data)).width == card.WIDTH
            bowl_an_over(state)
        if innings == 1:
            cipl_match.end_first_innings(state)
    assert len(urls) == len(set(urls)) and max(map(len, urls)) < 1000


def test_long_names_nine_runs_and_a_long_over_fit(match):
    state = match["state"]
    bowl_an_over(state)
    for player in state["batting_order"]:
        player["name"] = "Venkatanarasimharajuvaripeta Subramaniam 🏏"
    state.update(total_runs=187, wickets=10, bat_team_name="ಬೆಂಗಳೂರು", bat_team_code="",
                 last_over_timeline=["9", "Wd", "Nb", "W", "Lb", "Wd", "6", "4", "1", "0", "Wd", "2", "3"])
    view = card.view_from_state(state)
    assert view["ac"] == "BAT" and "🏏" not in view["bat"][0][0] and len(view["l"]) == 12
    card.render(view)


def test_links_cannot_be_made_up_or_changed(match):
    import admin
    token = card.encode(card.view_from_state(match["state"]))
    client = admin.app.test_client()
    good = client.get(f"/ispl-card/{token}.jpg")
    assert good.status_code == 200 and good.mimetype == "image/jpeg"
    body, signature = token.split(".")
    for bad in (f"{body[:-2]}AA.{signature}", f"{body}.{'0' * 32}", body, "é.é", "x" * 5000):
        assert card.decode(bad) is None
        assert client.get(f"/ispl-card/{bad}.jpg").status_code == 404


def test_no_signing_key_means_no_pictures(match, monkeypatch):
    token = card.encode(card.view_from_state(match["state"]))
    monkeypatch.delenv("BOT_TOKEN")
    assert cp._ispl_picture_url(match["state"]) is None
    assert card.decode(token) is None
