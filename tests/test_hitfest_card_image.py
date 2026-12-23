"""HitFest's pictures: what they show, when they go out, how they fail."""

import asyncio
import copy
import io
import json
import random
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image
from telegram.error import BadRequest

from handlers import hitfest as H
from services import (community_config_service as config, hitfest_card_image as card, hitfest_engine as E,
                      hitfest_theme as theme, ispl_card_image, ispl_card_sender, rich_message as R)

STARS = ["Chris Gayle", "AB de Villiers", "Sophie Devine", "Andre Russell", "Jos Buttler", "Suryakumar Yadav"]


def battle(names=("Asha", "Bo", "Cy"), overs=2, *, mode="classic", fmt="power_bash", live="live"):
    players = [E.participant(100 + i, i + 1, name) for i, name in enumerate(names)]
    for i, p in enumerate(players):
        p["trio"] = [dict(name=STARS[(i + k) % len(STARS)], rating=92 + k, version="Base") for k in range(3)]
        p["order"] = [0, 1, 2]
    bowler = dict(name="Jasprit Bumrah", bowl_style="Fast Pacer", bowl_hand="Right")
    state = dict(players=players, overs=overs, mode=mode, format=fmt, message_mode=live, owner=100,
                 round=0, index=0, engine="v4", bowlers=[bowler], delivery_seq=0, alloc_seed=1)
    E.freeze(state)
    E.start(state, 0)
    return dict(id=12, chat=-5, state=state, status="active", deadline=0, revision=1, score=10, control=None)


def ball(b, outcome, runs=None, legal=True, **more):
    s = b["state"]
    runs = {"wicket": 0, "wide": 1, "noball": 1, "lb": 1}.get(outcome) if runs is None else runs
    runs = int(outcome) if runs is None else runs
    return E._apply_delivery(s, E.active(s), outcome=outcome, runs=runs, legal=legal, manual=True, shot="Loft", **more)


def over(b, *outcomes):
    for outcome in outcomes:
        ball(b, outcome)
    return E.finish_turn(b["state"])


def view_in(blocks):
    links = [x["photo"]["media"] for x in blocks if x["type"] == "photo"]
    return ispl_card_image.decode(links[0].rsplit("/", 1)[1][:-4]) if links else None


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setattr(config, "get", lambda path, default=None, **_: default)
    monkeypatch.setattr(ispl_card_image, "_refused", {})
    ispl_card_sender._file_ids.clear()
    R.reset_support_latch()


# ── One ball ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("outcome, legal, kind, word, note", [
    ("6", True, "6", "SIX", "Chris Gayle"),
    ("4", True, "4", "FOUR", "Chris Gayle"),
    ("0", True, "0", "DOT BALL", "Chris Gayle"),
    ("2", True, "r", "2 RUNS", "Chris Gayle"),
    ("wide", False, "x", "WIDE", "+1, bowl it again"),
    ("noball", False, "x", "NO BALL", "+1, free hit next"),
    ("lb", True, "x", "LEG BYE", "+1"),
])
def test_the_headline_says_what_happened(outcome, legal, kind, word, note):
    b = battle()
    ball(b, outcome, legal=legal, off_bat=outcome != "lb")
    assert card.live_view(b)["x"] == [kind, word, note]


def test_a_wicket_and_a_run_of_sixes():
    b = battle()
    assert card.live_view(b)["x"][1] == "READY"
    ball(b, "6")
    ball(b, "6")
    assert card.live_view(b)["x"][1] == "SIX AGAIN"
    ball(b, "6")
    assert card.live_view(b)["x"][1:] == ["3 SIXES", "Chris Gayle, in a row"]
    ball(b, "wicket", how="Caught")
    view = card.live_view(b)
    assert view["x"] == ["W", "OUT", "Chris Gayle, caught"]
    assert view["s"] == "18/1" and view["b"] == ["6", "6", "6", "W", "", ""]
    assert [row[0] for row in view["bat"]] == ["Sophie Devine", "AB de Villiers"]


def test_extras_take_no_slot_and_autoplay_is_marked():
    b = battle()
    ball(b, "noball", 5, legal=False)
    ball(b, "4", source="timeout")
    assert card.live_view(b)["b"] == ["NB+4", "4*", "", "", "", "", ""]


def test_the_goal_follows_the_best_other_score():
    b = battle()
    assert card.live_view(b)["g"][0] == "SET THE PACE"
    over(b, "6", "6", "0", "0", "0", "0")
    ball(b, "4")
    assert card.live_view(b)["g"] == ["NEEDS 9 TO LEAD", "Asha has 12, 5 balls left"]
    ball(b, "6")
    ball(b, "4")
    assert card.live_view(b)["g"] == ["LEADS BY 2", "ahead of Asha, 3 balls left"]


def test_a_manager_keeps_one_colour_when_rounds_reshuffle_the_order():
    b = battle()
    before = {p["name"]: card.live_view(b)["c"] for p in [E.active(b["state"])]}
    for _ in range(3):
        over(b, "1", "1", "1", "1", "1", "1")
    while E.active(b["state"])["name"] != "Asha":
        over(b, "0", "0", "0", "0", "0", "0")
    assert card.live_view(b)["c"] == before["Asha"] == 0


def test_the_clock_is_never_in_the_picture():
    b = battle()
    ball(b, "4")
    first = card.picture_url(b, "live")
    b.update(deadline=999999, revision=8)
    assert card.picture_url(b, "live") == first


# ── The other pages ──────────────────────────────────────────────────────

def test_the_turn_page_tells_the_last_over_first():
    b = battle(overs=2)
    assert card.turn_view(b)["l"] is None
    ball(b, "wide", legal=False)
    over(b, "6", "4", "0", "wicket", "1", "1")
    view = card.turn_view(b)
    assert view["who"] == "Bo" and view["e"] == 0
    assert view["l"] == ["Asha", 0, "13/1", ["WD", "6", "4", "0", "W", "1", "1"], False]
    assert view["trio"][0] == ["AB de Villiers", 92]
    assert view["r"][0][:3] == [1, "Asha", 13]
    over(b, *"111111")
    over(b, *"222222")
    assert card.turn_view(b)["e"] == 1


def test_the_cover_names_a_winner_a_tie_and_a_forfeit():
    b = battle(overs=1, fmt="super_over")
    over(b, *"666666")
    over(b, *"444444")
    E.active(b["state"])["forfeited"] = True
    over(b, *"111111")
    view = card.cover_view(b)
    assert view["win"] == ["Asha"] and view["s"] == 36 and view["st"] == [6, 0, 0]
    assert [row[1] for row in view["rows"]] == ["Asha", "Bo", "Cy"] and view["rows"][2][6]
    assert view["aw"][0] == ["Most sixes", "Asha", "6 sixes"]
    tie = battle(("Al", "Al"), overs=1)
    over(tie, *"444444")
    over(tie, *"444444")
    view = card.cover_view(tie)
    assert view["ties"] == 2 and view["st"] is None
    assert card.render(view).size[0] == theme.WIDTH


def test_names_the_fonts_cannot_write():
    assert theme.plain("Şükrü Łukasz 🔥") == "Sükrü Lukasz"
    assert theme.plain("🔥🔥", "Player 2") == "Player 2"
    view = card.cast_view(battle(("विराट", "Bo")))
    assert [row[0] for row in view["rows"]] == ["Player 1", "Bo"]


def test_a_full_lobby_with_long_names_fits_the_link_and_draws():
    b = battle([f"@a_very_long_telegram_name_{i}" for i in range(12)], overs=1)
    for page in ("cast", "turn", "live"):
        url = card.picture_url(b, page)
        assert Image.open(io.BytesIO(ispl_card_image.jpeg_for(url.rsplit("/", 1)[1][:-4]))).width == theme.WIDTH
    while over(b, *"123461"):
        pass
    view = card.cover_view(b)
    assert len(view["rows"]) == card.MAX_ROWS and view["more"] == 2
    card.render(view)


def test_an_old_drawing_is_not_served():
    assert card.jpeg({**card.live_view(battle()), "v": 0}) is None


# ── On the cards ─────────────────────────────────────────────────────────

def test_the_ball_card_leads_with_the_picture_and_folds_the_figures():
    b = battle()
    ball(b, "6")
    before = json.dumps(b, sort_keys=True)
    blocks, fallback = H._live_card_view(b, False)
    assert json.dumps(b, sort_keys=True) == before
    assert blocks[0]["type"] == "photo" and view_in(blocks)["p"] == "live"
    assert not any(x["type"] == "table" for x in blocks)
    assert [x["type"] for x in blocks[-1]["blocks"]].count("table") == 2
    # What the captain acts on stays in the open, and the plain text loses nothing.
    assert "NEXT BALL" in json.dumps(blocks[:-1]) and "6/0 (0.1)" in fallback
    over(b, "1")
    blocks, _ = H._live_card_view(b, True)
    assert view_in(blocks)["p"] == "turn" and "YOU'RE UP" in json.dumps(blocks[:-1], ensure_ascii=False)


def test_switched_off_leaves_the_cards_as_they_were(monkeypatch):
    b = battle()
    ball(b, "6")
    monkeypatch.setattr(config, "get", lambda path, default=None, **_: False if "graphic" in path else default)
    blocks, _ = H._live_card_view(b, False)
    assert blocks[0]["type"] == "heading" and not any(x["type"] in ("photo", "details") for x in blocks)


def test_the_switch_is_on_the_admin_page_and_on_by_default():
    import admin_hitfest
    assert "graphic_card" in admin_hitfest._CONFIG_FLAGS
    assert config.DEFAULTS["hitfest"]["graphic_card"] is True


def test_the_line_up_is_shown_before_play_and_only_once_dealt():
    b = battle()
    b["status"] = "ready_check"
    assert view_in(H.render(b)[0])["p"] == "cast"
    b["state"]["players"][0]["trio"] = None
    assert view_in(H.render(b)[0]) is None


def test_a_broken_picture_never_stops_the_card(monkeypatch):
    b = battle()
    monkeypatch.setitem(card._VIEWS, "live", lambda b: 1 / 0)
    assert H._live_card_view(b, False)[0][0]["type"] == "heading"


class Telegram:
    """Takes rich messages; ``refuse`` turns every picture down."""

    def __init__(self, refuse=False):
        self.refuse, self.calls, self.last, self.texts = refuse, [], 20, []
        for quiet in ("pin_chat_message", "unpin_chat_message", "edit_message_reply_markup", "edit_message_text"):
            setattr(self, quiet, AsyncMock())

    async def send_message(self, chat, text, **_):
        self.texts.append(text)
        self.last += 1
        return SimpleNamespace(message_id=self.last)

    async def _post(self, endpoint, data, **_):
        blocks = data["rich_message"].get("blocks") or []
        media = next((x["photo"]["media"] for x in blocks if x["type"] == "photo"), None)
        if media and self.refuse:
            raise BadRequest("wrong file identifier")
        self.calls.append((endpoint, media, blocks))
        self.last += endpoint == "sendRichMessage"
        sent = [{"type": "photo", "photo": [{"file_id": f"F{len(self.calls)}", "file_unique_id": "u",
                                             "width": 1, "height": 1}]}] if media else []
        return {"message_id": data.get("message_id", self.last), "date": 0, "chat": {"id": -5, "type": "group"},
                "rich_message": {"blocks": sent}}


def play(b, bot, *, rng=random.Random(4)):
    """A whole battle through the real publisher."""
    s = b["state"]
    with patch.object(H.S, "message_ids", return_value=True), patch.object(H, "_sync_polls", AsyncMock(return_value=False)):
        asyncio.run(H.publish(bot, b))
        while True:
            ball(b, rng.choice(["1", "4", "6", "0", "wicket"]))
            more = E.finish_turn(s) if E.over_done(s) else True
            if not more:
                b["status"] = "completed"
            asyncio.run(H.publish(bot, b))
            if not more:
                return


def test_a_whole_battle_through_the_publisher():
    b, bot = battle(("Asha", "Bo"), overs=1), Telegram()
    play(b, bot)
    sent = [(media, blocks) for endpoint, media, blocks in bot.calls if endpoint == "sendRichMessage"]
    assert len(sent) == b["state"]["delivery_seq"] + 1          # a card a ball, then the cover
    assert all(media.startswith("attach://") for media, _ in sent)
    assert not bot.texts


def test_minimal_mode_puts_the_cover_on_the_pinned_card():
    b, bot = battle(("Asha", "Bo"), overs=1, live="minimal"), Telegram()
    play(b, bot)
    assert [media for _, media, _ in bot.calls][:-1] == [None] * (len(bot.calls) - 1)
    assert bot.calls[-1][1].startswith("attach://")


def test_refused_pictures_leave_a_full_text_battle():
    b, bot = battle(("Asha", "Bo"), overs=1), Telegram(refuse=True)
    play(b, bot)
    cards = [blocks for endpoint, _, blocks in bot.calls if endpoint == "sendRichMessage"]
    assert len(cards) + len(bot.texts) == b["state"]["delivery_seq"] + 1


def test_a_card_redrawn_unchanged_is_not_uploaded_again():
    b, bot = battle(), Telegram()
    ball(b, "6")
    with patch.object(H.S, "message_ids", return_value=True), patch.object(H, "_sync_polls", AsyncMock(return_value=False)):
        asyncio.run(H._publish_live_card(bot, b, None))
        b["state"]["live_card"]["turn"] = H._live_identity(b["state"])[0]
        ball(b, "4")
        asyncio.run(H._publish_live_card(bot, b, None))
        asyncio.run(H._publish_live_card(bot, b, None))
    assert bot.calls[-2][1].startswith("attach://") and bot.calls[-1][1].startswith("F")
