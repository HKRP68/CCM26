"""An owner names the captain: the choice, the Mini App's address, /skipper, and the screen."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

import pytest

from test_team_sheet import ELEVEN, FIVE, empty, world  # noqa: F401  (fixtures)
from handlers import stats_bot as S, stats_club as H
from models import CaptainMatchPerformance, ChallengePlayer, ChallengeTeam, TournamentDynamicsConfig
from services import captain_broadcast_branding as brand, team_captain as K
from services.stats_hub import club
from services.tournament_dynamics_config import invalidate_cache
from test_stats_hub import TOKEN, signed


@pytest.fixture
def side(world):  # noqa: F811
    """The world with Team Management on."""
    row = world.db.query(TournamentDynamicsConfig).first() or TournamentDynamicsConfig()
    row.enabled = True
    world.db.add(row)
    world.tour.dynamics_enabled, world.tour.dynamics_strength = True, "normal"
    world.db.commit()
    invalidate_cache()

    def captain(team=None):
        world.db.expire_all()
        return brand.designated_captain(world.db, world.db.get(ChallengeTeam, (team or world.team).challenge_team_id))
    world.captain = lambda team=None: (lambda p: p and p.name)(captain(team))
    world.choose = lambda name, **more: K.choose(world.db, world.tour, world.team, world.men[name].id, **more)
    world.board = lambda: (world.db.expire_all(), K.board(world.db, world.tour, world.team))[1]
    return world


@pytest.fixture
def web(side):
    from services.stats_hub.web import create_app
    client, where = create_app(TOKEN).test_client(), f"/api/me/captain/{side.tour.id}/{side.team.id}"

    def ask(user, body=None, path=where):
        head = {"Authorization": "tma " + signed(user, TOKEN)}
        return client.get(path, headers=head) if body is None else client.post(path, headers=head, json=body)
    return ask


def test_the_owner_chooses_and_the_rest_of_the_branding_stays(side):
    row = side.db.get(ChallengeTeam, side.team.challenge_team_id)
    row.broadcast_branding_json = json.dumps(dict(preset="x", portraits={"1": {"a": 1}}))
    side.db.commit()
    assert side.captain() is None and "No captain" in K.words(side.board())
    assert side.choose("Bat 1", only=side.owner) == "Bat 1" and side.captain() == "Bat 1"
    kept = brand.read_branding(side.db.get(ChallengeTeam, side.team.challenge_team_id))
    assert kept["preset"] == "x" and kept["portraits"] == {"1": {"a": 1}}
    side.choose("Bowl 1")
    assert side.captain() == "Bowl 1" and side.captain(side.teams[1]) is None
    assert K.words(side.board()) is None


def test_who_cannot_be_chosen_and_who_cannot_choose(side):
    side.choose("Bat 1")
    with pytest.raises(K.Refused, match="not in your squad"):
        K.choose(side.db, side.tour, side.team, side.foes["Bat 1"].id)
    with pytest.raises(K.Refused, match="could not be read"):
        K.choose(side.db, side.tour, side.team, ["x"])
    with pytest.raises(K.Refused, match="don't run this team"):
        side.choose("Bat 2", only=side.rival)
    side.tour.status = "completed"
    side.db.commit()
    with pytest.raises(K.Refused, match="can't be named"):
        side.choose("Bat 2")
    assert side.captain() == "Bat 1"


def test_what_each_gives_and_what_is_wrong_with_the_one_there_is(side):
    side.save()
    side.choose("Round 1")
    board = side.board()
    gives = {p["name"]: p["bonus"] for p in board["players"]}
    assert "batting and bowling for everyone" in gives["Round 1"] and "all bowlers" in gives["Bowl 1"] and "all batsmen" in gives["Keeper"]
    assert board["sheet"] and board["name"] == "Round 1" and K.words(board) is None
    side.choose("Bat 7")
    assert "not in your saved Playing XI" in K.words(side.board())
    side.choose("Bat 1")
    side.hurt("Bat 1")
    assert "injured" in K.words(side.board()) and side.board()["players"][-1]["name"] == "Bat 1"


def test_a_change_costs_unity_unless_the_old_captain_is_hurt(side):
    assert side.board()["cost"] == 0            # nobody has led a match yet
    side.db.add(CaptainMatchPerformance(tournament_id=side.tour.id, tournament_team_id=side.team.id, source_match_id=1, seq=1, captain_roster_id=side.men["Bat 1"].id, captain_name="Bat 1"))
    side.db.commit()
    assert (side.board()["cost"], side.board()["last_name"]) == (3, "Bat 1")
    side.hurt("Bat 1")
    assert side.board()["cost"] == 0


def test_a_player_who_left_is_no_captain(side):
    side.choose("Bat 1")
    side.db.get(ChallengePlayer, side.men["Bat 1"].id).team_id = side.teams[1].challenge_team_id
    side.db.commit()
    assert side.captain() is None and club.captain(side.db, side.tour.id, side.team.id)["name"] is None


def test_the_address_is_for_the_people_who_run_the_team(side, web):
    first = web(side.owner)
    assert first.status_code == 200 and first.headers["Cache-Control"] == "private, no-store" and first.json["captain"] is None
    done = web(side.owner, dict(captain=side.men["Bat 2"].id))
    assert done.status_code == 200 and done.json["name"] == "Bat 2" and done.json["state"] == dict(name="Bat 2", words=None)
    assert web(side.rival).status_code == 403 and web(side.rival, dict(captain=side.men["Bat 3"].id)).status_code == 403
    assert web(side.owner, dict(captain=side.foes["Bat 3"].id)).status_code == 400 and web(side.owner, {}).status_code == 400
    assert side.captain() == "Bat 2"
    me = web(side.owner, path="/api/me").json
    assert [t["captain"]["name"] for t in me["teams"] if t["id"] == side.team.id] == ["Bat 2"]


def send(side, text, person=None, chat="private"):
    said = []

    async def rich(_message, _blocks, html, reply_markup=None, **_more):
        said.append((html, reply_markup))
    message = N(text=text, reply_text=AsyncMock(), reply_chat_action=AsyncMock(), chat_id=5)
    update = N(effective_message=message, effective_chat=N(type=chat, id=5), effective_user=N(id=person or side.owner), callback_query=None)
    context = N(args=text.split()[1:], bot=N(username="HQBot"), chat_data={}, application=N(bot_data=dict(stats_site="https://hq")))
    with patch("handlers.stats_bot.reply_rich", rich):
        asyncio.run(H.skipper(update, context))
    return said[0]


def buttons(keys):
    return [b for row in keys.inline_keyboard for b in row if b.callback_data]


def test_skipper_by_name_and_by_button(side):
    words, keys = send(side, "/skipper")
    assert "No captain is set" in words and len(buttons(keys)) == 8 and side.captain() is None
    words, keys = send(side, "/skipper bat")
    assert "Which one?" in words and side.captain() is None and {b.text.split(" (")[0] for b in buttons(keys)} <= {f"Bat {n}" for n in range(1, 8)}
    words, _keys = send(side, "/skipper bowl 3")
    assert "Bowl 3 is your captain" in words and side.captain() == "Bowl 3"
    assert "Nobody in your squad is called zzz" in send(side, "/skipper zzz")[0]
    assert "You don't run a team" in send(side, "/skipper bowl 1", person=999)[0].replace("&#x27;", "'")

    def tap(person, data):
        query = N(data=data, from_user=N(id=person), answer=AsyncMock(), message=None)
        update, context = N(callback_query=query, effective_chat=N(type="private", id=5), effective_message=None), N(application=N(bot_data={}), bot=N(username="HQBot"))
        with patch("handlers.stats_club.edit_rich", AsyncMock()) as drawn:
            asyncio.run(H.skipper_pressed(update, context))
        return query.answer.await_args.args[0], drawn.await_count
    data = next(b.callback_data for b in buttons(send(side, "/skipper")[1]) if b.text.startswith("Bat 2"))
    assert len(data) <= 64
    assert tap(side.rival, data) == ("Only the owner and co-owners of a team can name its captain.", 0) and side.captain() == "Bowl 3"
    assert tap(side.owner, data) == ("Bat 2 is your captain.", 1) and side.captain() == "Bat 2"


def test_a_match_that_is_on_keeps_its_captain(side):
    """The snapshot is taken as the match starts; a later choice is for the next one."""
    from services import tournament_dynamics as TD
    side.choose("Bat 1")
    xi = [dict(roster_id=p.id, category="Batsman") for p in (side.men["Bat 1"], side.men["Bat 2"])]
    taken = TD._branding_captain(side.db, side.team.challenge_team_id, xi)
    side.choose("Bat 2")
    side.db.expire_all()
    assert taken == side.men["Bat 1"].id and TD._branding_captain(side.db, side.team.challenge_team_id, xi) == side.men["Bat 2"].id


def test_the_screen(side):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    side.save()
    side.choose("Bat 1")
    board = dict(side.board(), cost=3, last=side.men["Bat 1"].id, state=dict(name="Bat 1", words=None))
    data = json.dumps(dict(board=board, next=side.men["Bat 7"].id, now=side.men["Bat 1"].id))
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_captain_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr
