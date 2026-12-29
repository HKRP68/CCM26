"""Naming a team in Stats HQ: the Mini App's address, /teamsheet, the owner's messages, and the website's form."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from test_team_sheet import ELEVEN, FIVE, empty, world  # noqa: F401  (fixtures)
from handlers import stats_bot as S, stats_club as H
from services import team_sheet as T
from services.stats_hub import club, owner_news
from test_stats_hub import TOKEN, signed


@pytest.fixture
def web(world):  # noqa: F811
    from services.stats_hub.web import create_app
    client = create_app(TOKEN).test_client()
    where = f"/api/me/team/{world.tour.id}/{world.team.id}"

    def ask(user, body=None, where=where, token=TOKEN):
        head = {"Authorization": "tma " + signed(user, token)}
        return client.get(where, headers=head) if body is None else client.post(where, headers=head, json=body)
    ask.client, ask.where = client, where
    return ask


def test_an_owner_reads_and_saves_their_team(world, web):
    first = web(world.owner)
    assert first.status_code == 200 and first.headers["Cache-Control"] == "private, no-store"
    assert first.json["saved"] == {} and first.json["state"]["state"] == "none" and len(first.json["best"]["xi"]) == 11
    done = web(world.owner, dict(plan="main", xi=world.ids(ELEVEN), impact=world.ids(FIVE)))
    assert done.status_code == 200 and done.json["state"]["state"] == "ready"
    world.db.expire_all()
    assert world.named()["xi"] == ELEVEN and world.named()["impact"] == FIVE
    me = web.client.get("/api/me", headers={"Authorization": "tma " + signed(world.owner)}).json
    assert [t["sheet"]["state"] for t in me["teams"] if t["id"] == world.team.id] == ["ready"]


def test_nobody_else_sees_or_changes_it(world, web):
    world.save()
    body = dict(plan="main", xi=world.ids(ELEVEN[::-1]), impact=world.ids(FIVE))
    for reply in (web(world.rival), web(world.rival, body), web(world.owner, body, token="1:other"), web.client.get(web.where), web.client.post(web.where, json=body)):
        assert reply.status_code == 403 and "saved" not in reply.json
    other = f"/api/me/team/{world.tour.id + 50}/{world.team.id}"        # the team isn't in that tournament
    assert web(world.owner, body, where=other).status_code == 403
    world.db.expire_all()
    assert world.named()["xi"] == ELEVEN


def test_a_team_against_the_rules_is_refused_in_words(world, web):
    for body, words in ((dict(plan="main", xi=world.ids(ELEVEN[:10]), impact=world.ids(FIVE)), "You have 10"), (dict(plan="main", xi=world.ids(ELEVEN), impact=world.ids(FIVE[:4])), "exactly 5"),
                        (dict(plan="other", xi=world.ids(ELEVEN), impact=world.ids(FIVE)), "Bat First XI"), (dict(plan="main", xi=["x"] * 11, impact=[]), "could not be read"),
                        (dict(plan="main", xi=5, impact={}), "could not be read"), ([1], "could not be read"), (dict(plan=["main"], xi=world.ids(ELEVEN), impact=world.ids(FIVE)), "Bat First XI")):
        answer = web(world.owner, body)
        assert answer.status_code == 400 and words in answer.json["message"], (body, answer.json)
    assert T.saved(world.db, world.team.id) == {}


def test_the_bowling_eleven_is_removed_and_the_main_one_stays(world, web):
    world.save()
    world.save(ELEVEN[::-1], plan="bowl")
    assert set(web(world.owner).json["saved"]) == {"main", "bowl"}
    assert set(web(world.owner, dict(plan="bowl", clear=True)).json["saved"]) == {"main"}


def test_it_is_closed_where_teams_are_not_named_ahead(world, web):
    world.tour.team_sheets_enabled = False
    world.db.commit()
    assert web(world.owner).status_code == 404 and club.sheet(world.db, world.tour.id, world.team.id) is None
    assert web(world.owner, dict(plan="main", xi=world.ids(ELEVEN), impact=world.ids(FIVE))).status_code in (400, 404)


# ── In the chat ──────────────────────────────────────────────────────

class Asked:
    def __init__(self, person, chat="private", data=None, text="/teamsheet"):
        self.sent, self.cards = AsyncMock(), []
        message = SimpleNamespace(text=text, reply_text=self.sent, reply_chat_action=AsyncMock(), chat_id=5)
        user = SimpleNamespace(id=person, first_name="A")
        self.query = SimpleNamespace(data=data, from_user=user, answer=AsyncMock(), message=message) if data else None
        self.update = SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(type=chat, id=5), effective_user=user, callback_query=self.query)
        self.context = SimpleNamespace(args=text.split()[1:], bot=SimpleNamespace(username="HQBot"), chat_data={}, application=SimpleNamespace(bot_data={}))

    def run(self, handler):
        async def rich(_message, _blocks, html, reply_markup=None, **_more):
            self.cards.append((html, reply_markup))
        with patch("handlers.stats_bot.reply_rich", rich):
            asyncio.run(handler(self.update, self.context))
        return self.cards[0] if self.cards else (self.sent.await_args.args[0] if self.sent.await_args else None, None)


def test_the_command_shows_only_your_own_team_and_saves_one_in_a_tap(world):
    html, keys = Asked(world.owner).run(H.teamsheet)
    assert "No team is saved" in html
    best = [b for row in keys.inline_keyboard for b in row if b.callback_data][0]
    assert best.callback_data == f"xi:best:{world.tour.id}:{world.team.id}"
    stranger = Asked(world.rival, data=best.callback_data)
    stranger.run(H.set_right)
    assert not stranger.cards and "Only the owner" in stranger.query.answer.await_args.args[0] and T.saved(world.db, world.team.id) == {}
    tap = Asked(world.owner, data=best.callback_data)
    html, _ = tap.run(H.set_right)
    assert "✅ Ready" in html and "1. " in html and "Impact options: " in html
    world.db.expire_all()
    assert set(T.saved(world.db, world.team.id)) == {"main"}
    html, _ = Asked(world.rival).run(H.teamsheet)
    assert "Alpha" not in html and "Bravo" in html


def test_a_group_never_sees_the_team(world):
    world.save()
    asked = Asked(world.owner, chat="supergroup")
    asked.run(H.teamsheet)
    words, keys = asked.sent.await_args.args[0], asked.sent.await_args.kwargs["reply_markup"]
    assert not asked.cards and "secret" in words and "Bat 1" not in words
    assert keys.inline_keyboard[0][0].url == "https://t.me/HQBot?start=teamsheet"


def test_the_button_at_the_toss_opens_it(world):
    world.save()
    html, _ = Asked(world.owner, text="/start teamsheet").run(S.start)
    assert "Bat First XI:" in html and "1. Keeper" in html and "Impact options: Bat 5" in html and "Bowl First XI: the same team." in html


def test_an_injury_is_said_and_put_right(world):
    world.save()
    world.save(["Bowl 6" if n == "Bat 4" else n for n in ELEVEN], ["Bat 4" if n == "Bowl 6" else n for n in FIVE], plan="bowl")
    html, _ = Asked(world.owner).run(H.teamsheet)
    assert "Bowl First XI: Bowl 6 for Bat 4." in html
    world.hurt("Bat 1")
    html, keys = Asked(world.owner).run(H.teamsheet)
    assert "Bat 1" in html.split("⚠️")[1]
    assert "needs a change" in "".join(owner_news._sheet(world.db, world.tour, world.team))
    Asked(world.owner, data=[b for row in keys.inline_keyboard for b in row if b.callback_data][0].callback_data).run(H.set_right)
    world.db.expire_all()
    kept = T.saved(world.db, world.team.id)
    assert set(kept) == {"main", "bowl"} and all(world.men["Bat 1"].id not in s["xi"] + s["impact"] for s in kept.values())
    assert T.standing(world.db, world.tour, world.team)[0] == "ready"
    assert owner_news._sheet(world.db, world.tour, world.team) == ["📋 Your Playing XI is saved."]


# ── The website ──────────────────────────────────────────────────────

def test_the_website_form_there_and_back(world):
    page = T.website(world.db, world.tour, world.team.id)
    assert page["on"] and not page["kept"] and [place for _p, place in page["rows"]][:16] == [str(n) for n in range(1, 12)] + ["I"] * 5
    form = {f"p_{p['id']}": place for p, place in page["rows"]}
    T.save(world.db, world.tour, world.team, *T.from_form(form))
    world.db.expire_all()
    assert T.website(world.db, world.tour, world.team.id)["kept"]
    first = next(k for k, v in form.items() if v == "2")
    with pytest.raises(T.Refused, match="number 1"):
        T.from_form({**form, first: "1"})
    with pytest.raises(T.Refused, match="You have 10"):
        T.save(world.db, world.tour, world.team, *T.from_form({**form, first: ""}))


def test_a_team_that_changed_hands_is_not_overwritten(world):
    world.save()
    before = T.saved(world.db, world.team.id)
    world.team.owner_tg_id = world.team.user_tg_id = world.rival
    world.team.co_owners_json = None
    world.db.commit()
    with pytest.raises(T.Refused, match="don't run this team"):
        T.save(world.db, world.tour, world.team, world.ids(ELEVEN[::-1]), world.ids(FIVE), only=world.owner)
    with pytest.raises(T.Refused):
        T.clear(world.team.id, only=world.owner)
    world.db.expire_all()
    assert T.saved(world.db, world.team.id) == before


def test_the_websites_best_team_fills_the_plan_that_is_open(world):
    world.save()
    T.save_best(world.db, world.tour, world.team, T.BOWL)
    world.db.expire_all()
    kept = T.saved(world.db, world.team.id)
    assert set(kept) == {"main", "bowl"} and kept["main"]["xi"] == world.ids(ELEVEN)


def test_the_screens(world):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    world.hurt("Bat 7")
    board = T.board(world.db, world.tour, world.team)
    data = json.dumps(dict(board=board, eleven=world.ids(ELEVEN), five=world.ids(FIVE), hurt=world.men["Bat 7"].id, bowler=world.men["Bowl 1"].id, batter=world.men["Bat 5"].id), default=str)
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_sheet_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr
