"""The home ground outside the rules: Stats HQ's address and /ground, the owner's messages, the website and the picture."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from test_home_ground import THREE, ground  # noqa: F401  (fixtures)
from test_team_sheet import empty, world  # noqa: F401
from test_team_sheet_hq import Asked
from handlers import named_teams, stats_bot as S, stats_club as H
from services import home_ground as G
from services.stats_hub import club, owner_news
from test_stats_hub import TOKEN, signed


@pytest.fixture
def web(ground):  # noqa: F811
    from services.stats_hub.web import create_app
    client, where = create_app(TOKEN).test_client(), f"/api/me/ground/{ground.tour.id}/{ground.team.id}"

    def ask(user, body=None, where=where):
        head = {"Authorization": "tma " + signed(user, TOKEN)}
        reply = client.get(where, headers=head) if body is None else client.post(where, headers=head, json=body)
        ground.db.expire_all()
        return reply
    ask.client, ask.where = client, where
    return ask


def test_an_owner_looks_after_the_ground(ground, web):  # noqa: F811
    first = web(ground.owner)
    assert first.status_code == 200 and first.headers["Cache-Control"] == "private, no-store" and first.json["state"]["state"] == "types"
    assert web(ground.owner, dict(types=THREE)).json["chosen"] and [p.type for p in ground.now()] == THREE
    match = ground.home()[0]
    chosen = web(ground.owner, dict(match=match.id, slot=2))
    assert chosen.status_code == 200 and ground.home()[0].ground_slot == 2 and chosen.json["matches"][0]["slot"] == 2
    assert web(ground.owner, dict(match=match.id, slot=None)).json["matches"][0]["slot"] is None and ground.home()[0].ground_slot is None
    ground.play(ground.home()[0])
    worn = next(p for p in ground.now() if p.wear)
    done = web(ground.owner, dict(job="roll", slot=worn.slot))
    assert done.json["job"]["done"] == dict(job="roll", slot=worn.slot) and ground.now()[worn.slot].wear == worn.wear - G.JOBS["roll"][1]
    me = web.client.get("/api/me", headers={"Authorization": "tma " + signed(ground.owner)}).json
    assert [t["ground"]["state"] for t in me["teams"] if t["id"] == ground.team.id] == [G.standing(ground.db, ground.tour, ground.team)[0]]


def test_nobody_else_touches_it_and_nonsense_is_refused(ground, web):  # noqa: F811
    ground.set()
    for reply in (web(ground.rival), web(ground.rival, dict(types=["Dead", "Dusty", "Hard"])), web.client.get(web.where), web.client.post(web.where, json=dict(types=THREE))):
        assert reply.status_code == 403 and "pitches" not in reply.json
    for body in (dict(types=["Dry", "Dry", "Flat"]), dict(types=["Dry", "Lava", "Flat"]), dict(types=None), dict(types=5), dict(types=[{}, [], 1]), dict(job="paint", slot=0), dict(job=["roll"], slot=0),
                 dict(job="roll", slot=9), dict(job="roll", slot="x"), dict(match="x", slot=0), dict(match=10 ** 9, slot=0), dict(match=ground.home()[0].id, slot=7), dict(match=ground.home()[0].id, slot=[1]), {}, [1], "x"):
        reply = web(ground.owner, body)
        assert reply.status_code == 400 and reply.json["message"], (body, reply.status_code, reply.json)
    assert [p.type for p in ground.now()] == THREE and ground.home()[0].ground_slot is None


def test_other_tournaments_have_no_ground(ground, web):  # noqa: F811
    ground.tour.pitch_mode = "host"
    ground.db.commit()
    assert web(ground.owner).status_code == 404 and club.ground(ground.db, ground.tour.id, ground.team.id) is None
    html, keys = Asked(ground.owner, text="/ground").run(H.ground)
    assert "use home grounds: the pitches come" in html
    assert owner_news._ground(ground.db, ground.tour, ground.team) == []


# ── In the chat ──────────────────────────────────────────────────────

def press(ground, keys, words, by=None):  # noqa: F811
    """Tap a button; returns ``(what the tap said, the card, its keys)``."""
    data = next(b.callback_data for row in keys.inline_keyboard for b in row if b.callback_data and words in b.text)
    asked, drawn = Asked(by or ground.owner, data=data), []

    async def edit(_query, _blocks, html, reply_markup=None):
        drawn.append((html, reply_markup))
    with patch("handlers.stats_club.edit_rich", edit):
        asyncio.run(H.ground_pressed(asked.update, asked.context))
    ground.db.expire_all()
    assert not asked.cards                      # the same message is changed, none is added
    return asked.query.answer.await_args.args[0], *(drawn[0] if drawn else (None, None))


def test_the_command_and_its_buttons(ground):  # noqa: F811
    html, _ = Asked(ground.owner, text="/ground").run(H.ground)
    assert "chosen your pitches. Open the ground" in html
    ground.set()
    ground.play(ground.home()[0])
    html, keys = Asked(ground.owner, text="/ground").run(H.ground)
    assert "1. Dry" in html and "Alpha" in html
    said, html, keys = press(ground, keys, "3. Flat")
    assert "pitch 3" in said and ground.home()[0].ground_slot == 2 and "✅ 3. Flat" in str(keys)
    _, html, more = press(ground, keys, "groundstaff job")
    assert "Rest" in html
    said, html, keys = press(ground, more, "Roll 1")
    assert "pitch 1" in said and "The next job comes after your next match" in html and "groundstaff job" not in str(keys)
    said, html, _ = press(ground, more, "Water 2")          # an old message: one job is all there is
    assert html is None and said


def test_the_team_that_has_a_ground_is_found_first(ground, monkeypatch):  # noqa: F811
    """The chat's tournament has no home grounds, another one of theirs has."""
    other = SimpleNamespace(id=ground.tour.id + 1, name="Other Cup", status="active", pitch_mode="host")
    ground.set()
    monkeypatch.setattr(S, "choose", lambda *_a: (other, None))
    monkeypatch.setattr(club, "mine", lambda *_a: [(other, SimpleNamespace(id=99, name="Zulu")), (ground.tour, ground.team)])
    html, _ = Asked(ground.owner, text="/ground").run(H.ground)
    assert "Alpha" in html and "1. Dry" in html


def test_strangers_and_groups(ground):  # noqa: F811
    ground.set()
    _, keys = Asked(ground.owner, text="/ground").run(H.ground)
    said, html, _ = press(ground, keys, "3. Flat", by=ground.rival)
    assert "Only the owner" in said and html is None and ground.home()[0].ground_slot is None
    html, _ = Asked(ground.rival, text="/ground").run(H.ground)
    assert "Alpha" not in html
    asked = Asked(ground.owner, chat="supergroup", text="/ground")
    asked.run(H.ground)
    assert not asked.cards and asked.sent.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url == "https://t.me/HQBot?start=ground"
    assert Asked(ground.owner, text="/start ground").run(S.start)[0].count("Dry")


def test_the_buttons_that_are_drawn_are_the_buttons_that_are_heard(ground):  # noqa: F811
    import re
    from telegram.ext import CallbackQueryHandler, CommandHandler
    ground.set()
    ground.play(ground.home()[0])
    cards = [H.ground_card(ground.db, ground.tour, ground.team, more=m)[1] for m in (False, True)]
    data = [b.callback_data for rows in cards for row in rows for b in row]
    assert len(data) == 14 and all(re.match(H.GROUND, d) and len(d) <= 64 for d in data)
    added = []
    H.register(SimpleNamespace(add_handler=added.append))
    assert any(isinstance(h, CommandHandler) and "ground" in h.commands for h in added)
    assert any(isinstance(h, CallbackQueryHandler) and h.callback is H.ground_pressed for h in added)


def test_the_owner_hears_when_a_pitch_wears_out(ground):  # noqa: F811
    ground.set()
    assert not any("is now" in line for line in owner_news._ground(ground.db, ground.tour, ground.team))
    for _ in range(2):
        match = ground.home()[0]
        G.choose(ground.db, ground.tour, ground.team, match.id, 0)
        ground.db.expire_all()
        ground.play(ground.home()[0])
    lines = owner_news._ground(ground.db, ground.tour, ground.team)
    assert any("Pitch 1 (Dry) is now worn" in line for line in lines) and any("/ground" in line for line in lines)


# ── The picture before the toss ──────────────────────────────────────

def draft_of(ground, settled):  # noqa: F811
    match = ground.home()[0]
    teams = {t.id: t.challenge_team_id for t in ground.db.query(type(ground.team)).filter_by(tournament_id=ground.tour.id)}
    return dict(draft_id="d", chat_id=5, tournament_id=ground.tour.id, host_team=teams[match.team1_id], target_team=teams[match.team2_id], home_ground=settled,
                conditions=dict(weather="Hot", temperature=36, day_night="Night"))


def test_the_pitch_report_is_drawn_and_sent(ground):  # noqa: F811
    ground.set()
    match = ground.home()[0]
    settled = G.take(ground.db, ground.tour, match)
    ground.db.commit()
    from services import league_schedule_service as L
    sent = AsyncMock()
    with patch("services.scorecard_delivery.send_photo_with_retry", sent), patch.object(L, "fixture_for_pair", lambda session, *_a, **_k: session.get(type(match), match.id)), \
            patch.object(named_teams, "_match_name", lambda *_a: ("MATCH 1", "")):
        asyncio.run(named_teams.pitch_report(object(), draft_of(ground, settled)))
        assert sent.await_count == 1
        photo = sent.await_args.args[2]()
        assert photo.read(3) == b"\xff\xd8\xff" and "pitch 1: Dry" in sent.await_args.kwargs["caption"]
        asyncio.run(named_teams.pitch_report(object(), {**draft_of(ground, settled), "home_ground": None}))
        asyncio.run(named_teams.pitch_report(object(), {**draft_of(ground, settled), "called_off": True}))
        assert sent.await_count == 1
    with patch.object(named_teams, "_report", side_effect=RuntimeError):         # a broken picture never stops the match
        asyncio.run(named_teams.pitch_report(object(), draft_of(ground, settled)))


@pytest.mark.parametrize("kind", ["Dusty", "Dry", "Green", "Hard", "Even", "Bouncy", "Flat", "Dead"])
def test_every_pitch_can_be_drawn(kind):
    from services.s7 import pitch, preview
    view = preview.pitch_view()
    for wear, damp in ((0, False), (100, True)):
        view["ground"] = dict(slot=2, type=kind, wear=wear, damp=damp, level=G.level(wear))
        assert pitch.draw(view).size == (1280, 1172)


# ── The website and the app's drawing ────────────────────────────────

def test_the_website_shows_every_team_and_sets_types(ground):  # noqa: F811
    rows = G.website(ground.db, ground.tour)
    assert ground.team.id in [r["team"].id for r in rows] and all(len(r["pitches"]) == 3 for r in rows)
    ground.set()
    ground.play(ground.home()[0])
    with pytest.raises(G.Refused):
        G.set_types(ground.db, ground.tour, ground.team, ["Bouncy", "Hard", "Even"], only=ground.owner)
    G.set_types(ground.db, ground.tour, ground.team, ["Bouncy", "Hard", "Even"], force=True)
    ground.db.expire_all()
    assert [p.type for p in ground.now()] == ["Bouncy", "Hard", "Even"]
    ground.tour.pitch_mode = "host"
    assert G.website(ground.db, ground.tour) is None


def test_the_app_draws_the_public_pitches(ground):  # noqa: F811
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    ground.set()
    ground.play(ground.home()[0])
    data = json.dumps(dict(view=G.view(ground.db, ground.tour, ground.team), state=club.ground(ground.db, ground.tour.id, ground.team.id)), default=str)
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_ground_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr
