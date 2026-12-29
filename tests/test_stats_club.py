"""Stats HQ for team owners: the dressing room, /myclub, and the messages after a match."""
import asyncio
from datetime import datetime, timedelta
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pytest
from telegram.error import BadRequest, Forbidden, NetworkError, TimedOut

from test_stats_after_match import world  # noqa: F401  (the fixture)
from handlers import stats_club as H
from models import StatsHubNote, TournamentChannelPost as Note, TournamentMatch, TournamentTeam
from services import tournament_dynamics as TD
from services.stats_hub import after_match as A, club, owner_news as N, views

OWNER = 700100      # Mumbai; Delhi, Chennai and Kolkata follow


class Private:
    username = "HQBot"

    def __init__(self):
        self.sent, self.trouble = [], {}

    async def send_message(self, person, words, parse_mode=None, reply_markup=None, disable_notification=None):
        if person in self.trouble:
            raise self.trouble[person]
        self.sent.append((person, words, reply_markup))
        return SimpleNamespace(message_id=len(self.sent))


@pytest.fixture
def hall(world):  # noqa: F811
    """The same season with the dressing room on, and nobody written to yet."""
    from models import TournamentDynamicsConfig
    from services import tournament_dynamics_config as cfg
    db = world.db
    row = db.query(TournamentDynamicsConfig).first() or TournamentDynamicsConfig()
    row.enabled = True
    db.add(row)
    world.tour.dynamics_enabled = True
    db.flush()
    cfg.invalidate_cache()
    for fixture in world.played:
        TD.record_match_dynamics_abstract(db, fixture)
    db.commit()
    world.bot = Private()
    world.context.bot = world.bot
    world.letters = lambda: N.Letters(clock=lambda: world.clock.now)
    world.team = lambda name: db.query(TournamentTeam).filter_by(name=name).one()
    yield world
    cfg.invalidate_cache()


def new_result(world, winner=0):
    """The seventh match, Mumbai v Delhi, has just ended."""
    db = world.db
    fixture = db.query(TournamentMatch).filter_by(match_no=7).one()
    fixture.status, fixture.completed_at = "completed", datetime.utcnow().replace(microsecond=0) - timedelta(minutes=1)
    fixture.inn1_runs, fixture.inn1_wickets, fixture.inn1_balls, fixture.inn2_runs, fixture.inn2_wickets, fixture.inn2_balls = 199, 3, 120, 90, 10, 80
    fixture.winner_team_id, fixture.result_type, fixture.result_text = (fixture.team1_id, fixture.team2_id)[winner], "win", "Result 7"
    db.flush()
    from services import tournament_service as TS
    TS.recompute_standings(db, world.tour.id)
    TD.record_match_dynamics_abstract(db, fixture)
    db.commit()
    return fixture


def test_both_owners_are_told_once_what_happened_and_what_it_did(hall):
    for note in hall.played:
        note.completed_at -= timedelta(days=1)
    hall.db.commit()
    new_result(hall)
    desk = hall.letters()
    asyncio.run(desk.look(hall.context))
    assert not hall.bot.sent                    # the match chat comes first
    hall.look(desk)
    told = {person: words for person, words, _ in hall.bot.sent}
    assert set(told) == {OWNER, OWNER + 1} and len(hall.bot.sent) == 2
    mine = told[OWNER]
    now = club.room(hall.db, hall.tour, hall.team("Mumbai Masters"))
    last = now["path"][-1]
    assert "Won</b> v Delhi Dynamos · Match 7\n199/3 against 90/10" in mine
    assert f"Morale {last['morale_was']} → <b>{last['morale']}</b>" in mine and last["morale"] == now["morale"]
    assert last["why"][0].startswith("won") and "big margin" in mine and "No captain is set" in mine
    assert "1st of 4</b> ▲ from 2nd · 6 points · 3 won, 1 lost" in mine
    assert "Lost</b> v Mumbai Masters" in told[OWNER + 1] and "90/10 against 199/3" in told[OWNER + 1]
    rows = hall.bot.sent[0][2].inline_keyboard
    assert rows[0][0].web_app.url.endswith(f"/t/{hall.tour.id}/club/{hall.team('Mumbai Masters').id}") and rows[1][0].callback_data == "news:off"
    # Not again, also not by a restarted bot.
    hall.look(desk)
    hall.look(hall.letters())
    assert len(hall.bot.sent) == 2


def test_two_results_in_one_go_make_one_message(hall):
    for fixture in hall.played:
        fixture.completed_at -= timedelta(days=1)
    hall.played[4].completed_at = datetime.utcnow() - timedelta(minutes=5)      # Mumbai v Kolkata
    hall.db.commit()
    new_result(hall)
    hall.look(hall.letters())
    mine = [words for person, words, _ in hall.bot.sent if person == OWNER]
    assert len(mine) == 1 and "Match 5" in mine[0] and "Match 7" in mine[0]


def test_off_means_off_and_a_refusal_is_remembered_until_they_come(hall):
    N.choose(OWNER, N.OFF)
    hall.bot.trouble = {OWNER + 1: Forbidden("bot can't initiate conversation with a user"), OWNER + 2: BadRequest("Chat not found")}
    new_result(hall)
    desk = hall.letters()
    hall.look(desk)
    hall.look(desk)
    assert OWNER not in [person for person, *_ in hall.bot.sent]
    assert N.wants(OWNER + 1) == N.BLOCKED == N.wants(OWNER + 2)
    assert N.reached(OWNER + 1) == N.ON and N.reached(OWNER) == N.OFF
    hall.bot.trouble = {}
    hall.look(hall.letters())
    assert [person for person, *_ in hall.bot.sent].count(OWNER + 1) == 1       # now it arrives


def test_trouble_is_tried_again_but_never_doubled(hall):
    new_result(hall)
    hall.bot.trouble = {OWNER: NetworkError("reset"), OWNER + 1: TimedOut()}
    desk = hall.letters()
    hall.look(desk)
    hall.bot.trouble = {}
    hall.look(desk, 400)
    people = [person for person, *_ in hall.bot.sent]
    assert people.count(OWNER) == 1 and OWNER + 1 not in people                 # the slow one probably arrived


def test_the_website_can_switch_a_tournament_off(hall):
    N.switch_tournament(hall.tour.id, False)
    new_result(hall)
    hall.look(hall.letters())
    assert not hall.bot.sent
    N.switch_tournament(hall.tour.id, True)
    hall.look(hall.letters())
    assert hall.bot.sent
    listed = N.audience(hall.db, hall.tour)
    assert [(t.name, who) for t, who in listed][0] == ("Mumbai Masters", [("Owner", "told")])


def test_a_place_in_the_playoffs_is_told_even_when_others_decide_it(hall):
    """Chennai did not play, and hears it once."""
    from unittest.mock import patch
    for fixture in hall.played:
        fixture.completed_at -= timedelta(days=1)
    hall.db.commit()
    new_result(hall)
    chennai = hall.team("Chennai Chargers").id
    with patch.object(N, "fates", return_value={chennai: ("through", "✅ <b>Through to the playoffs</b>")}):
        hall.look(hall.letters())
        hall.look(hall.letters())
    told = [words for person, words, _ in hall.bot.sent if person == OWNER + 2]
    assert len(told) == 1 and "Through to the playoffs" in told[0]


def test_knocked_out_and_still_in(hall):
    db, tour = hall.db, hall.tour
    mum, dlh, che, kol = [hall.team(n).id for n in ("Mumbai Masters", "Delhi Dynamos", "Chennai Chargers", "Kolkata Kings")]
    tour.knockout_generated = True
    add = lambda stage, a, b, winner=None: db.add(TournamentMatch(tournament_id=tour.id, team1_id=a, team2_id=b, stage=stage, winner_team_id=winner,
                                                                  status="completed" if winner else "scheduled", result_type="win" if winner else None))
    add("qualifier1", mum, dlh, mum), add("eliminator", che, kol, che), add("qualifier2", dlh, che), add("final", mum, None)
    db.commit()
    fate = {team: what for team, (what, _words) in N.fates(db, tour).items()}
    assert fate == {mum: "through", dlh: "through", che: "through", kol: "out"}


def test_what_an_owner_reads_about_the_opponent(hall):
    """Match Ready, once there are results: public figures of the season."""
    from services import match_ready
    from services.stats_hub import book
    fixture = hall.db.query(TournamentMatch).filter_by(match_no=7).one()
    foe = hall.db.get(TournamentTeam, fixture.team2_id)
    seen = match_ready.scouting(hall.db, hall.tour, fixture, foe.id)
    best = max((p for p in book.read(hall.db, hall.tour).players.values() if p["tid"] == foe.id), key=lambda p: p["mvp"])
    assert seen["man"].startswith(best["name"] + ", ") and (f"{best['r']} runs" in seen["man"] or f"{best['w']} wicket" in seen["man"])
    assert seen["form"] and set(seen["form"]) <= set("WLTN") and seen["pitches"] == []


def test_the_table_place_before_a_match(hall):
    db, tour = hall.db, hall.tour
    before = club.places(db, tour)
    fixture = new_result(hall)
    for name in ("Mumbai Masters", "Delhi Dynamos", "Chennai Chargers", "Kolkata Kings"):
        team = hall.team(name)
        assert club.place_without(db, tour, team, [fixture]) == before[team.id][0], name


def test_the_mini_app_gets_the_dressing_room_and_nothing_private(hall):
    team = hall.team("Mumbai Masters")
    page = views.team(hall.db, hall.tour, team.id)
    assert page["room"]["morale"] == team.morale and len(page["room"]["path"]) == 3 and page["stands"]["of"] == 4
    everyone = views.overview(hall.db, hall.tour)["rooms"]
    assert len(everyone) == 4 and everyone == sorted(everyone, key=lambda r: -(r["morale"] + r["unity"])) and "path" not in everyone[0]
    assert "70010" not in str(page) + str(everyone)
    hall.tour.dynamics_enabled = False
    hall.db.commit()
    assert views.team(hall.db, hall.tour, team.id)["room"] is None and views.overview(hall.db, hall.tour)["rooms"] == []


def ask(handler, hall, text, person=OWNER, chat="private"):
    sent = AsyncMock()
    message = SimpleNamespace(text=text, reply_text=sent, reply_chat_action=AsyncMock(), chat_id=5)
    update = SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(type=chat, id=5), effective_user=SimpleNamespace(id=person), callback_query=None)
    context = SimpleNamespace(args=text.split()[1:], bot=hall.bot, chat_data={}, application=hall.context.application)
    said = []

    async def rich(_message, _blocks, html, reply_markup=None, **_more):
        said.append((html, reply_markup))
    from unittest.mock import patch
    with patch("handlers.stats_bot.reply_rich", rich):
        asyncio.run(handler(update, context))
    return said[0] if said else (sent.await_args.args[0], sent.await_args.kwargs.get("reply_markup"))


def test_myclub_spirit_and_teamnews(hall):
    words, _keys = ask(H.myclub, hall, "/myclub")
    assert "Mumbai Masters" in words and "Morale" in words and "Next: v Delhi Dynamos, home, Eden Gardens" in words
    assert "You don't run a team" in ask(H.myclub, hall, "/myclub", 999)[0].replace("&#x27;", "'")
    assert "Delhi Dynamos" in ask(H.myclub, hall, "/myclub delhi")[0]
    assert "Chennai Chargers" in ask(H.spirit, hall, "/spirit")[0]
    assert "On." in ask(H.teamnews, hall, "/teamnews")[0]
    words, keys = ask(H.teamnews, hall, "/teamnews off")
    assert words.startswith("🔕 Off") and keys.inline_keyboard[0][0].callback_data == "news:on" and N.wants(OWNER) == N.OFF
    assert "private chat" in ask(H.teamnews, hall, "/teamnews", chat="supergroup")[0]


def test_the_button_under_a_message(hall):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    club_row = [InlineKeyboardButton("Open my club", url="https://x.example.com")]
    message = SimpleNamespace(text="🏏 Mumbai", reply_markup=InlineKeyboardMarkup([club_row, [InlineKeyboardButton("Stop", callback_data="news:off")]]))
    query = SimpleNamespace(data="news:off", from_user=SimpleNamespace(id=OWNER), message=message, answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
    asyncio.run(H.pressed(SimpleNamespace(callback_query=query), None))
    rows = query.edit_message_reply_markup.await_args.args[0].inline_keyboard
    assert N.wants(OWNER) == N.OFF and rows[0][0].text == "Open my club" and rows[1][0].callback_data == "news:on"
    assert hall.db.query(StatsHubNote).filter_by(key=f"dm:{OWNER}").one().value == "off"


def test_the_notes_hold_no_words(hall):
    new_result(hall)
    hall.look(hall.letters())
    rows = hall.db.query(Note).filter_by(kind=N.KIND).all()
    assert rows and all(row.status == A.SENT and not row.caption for row in rows)


# ── The Mini App ─────────────────────────────────────────────────────

def test_the_club_screens_draw_from_real_answers(hall):
    import json
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    side = hall.team("Mumbai Masters")
    data = json.dumps(dict(overview=views.overview(hall.db, hall.tour), team=views.team(hall.db, hall.tour, side.id), id=side.id), default=str)
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_club_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr


def test_the_mini_app_turns_only_your_own_messages_on_and_off(hall):
    from services.stats_hub.web import create_app
    from test_stats_hub import TOKEN, signed
    web = create_app(TOKEN).test_client()
    head = lambda user, token=TOKEN: {"Authorization": "tma " + signed(user, token)}
    assert web.get("/api/me", headers=head(OWNER)).json["news"] == N.ON
    answer = web.post("/api/me/news?to=off", headers=head(OWNER))
    assert (answer.status_code, answer.json) == (200, {"news": "off"}) and "no-store" in answer.headers["Cache-Control"]
    assert N.wants(OWNER) == N.OFF and N.wants(OWNER + 1) == N.ON
    assert web.get("/api/me", headers=head(OWNER)).json["news"] == N.OFF
    for headers in ({}, head(OWNER, "999999:" + "b" * 35)):
        assert web.post("/api/me/news?to=on", headers=headers).status_code == 403
    for value in ("blocked", "", "maybe"):
        assert web.post("/api/me/news?to=" + value, headers=head(OWNER)).status_code == 400
    assert web.get("/api/me/news?to=on", headers=head(OWNER)).status_code == 405
    assert N.wants(OWNER) == N.OFF


def test_season_seven_sides_keep_their_colour_and_badge():
    from services.stats_hub import book
    assert book.season_colour("Bihar Babuaans") == "#dcf01a"
    assert book.season_colour("Nobody XI") is None


def test_a_message_waits_for_start_in_the_same_run(hall):
    new_result(hall)
    hall.bot.trouble = {OWNER: Forbidden("bot can't initiate conversation with a user")}
    desk = hall.letters()
    hall.look(desk)
    hall.look(desk, 400)
    hall.bot.trouble = {}
    N.reached(OWNER)
    hall.look(desk, 400)
    hall.look(desk, 400)
    assert [person for person, *_ in hall.bot.sent].count(OWNER) == 1


def test_a_refusal_never_replaces_their_own_off(hall):
    N.choose(OWNER, N.OFF)
    N._blocked(OWNER)
    N._blocked(OWNER + 1)
    assert (N.wants(OWNER), N.wants(OWNER + 1)) == (N.OFF, N.BLOCKED)


def test_who_may_read_it_is_asked_again_before_it_goes(hall):
    team = hall.team("Mumbai Masters")
    assert N._may(hall.tour.id, team.id, OWNER) and not N._may(hall.tour.id, team.id, OWNER + 1)
    N.choose(OWNER, N.OFF)
    assert not N._may(hall.tour.id, team.id, OWNER)


def test_one_message_is_claimed_whole_or_not_at_all(hall):
    import database
    tid = hall.tour.id
    assert A._claim(database.engine, tid, "b", str(OWNER), N.KIND)
    assert N.Letters._claim_all(tid, ("a", "b"), str(OWNER)) == []
    assert A._claim(database.engine, tid, "a", str(OWNER), N.KIND)              # given back


def test_every_result_told_is_in_the_message(hall):
    team = hall.team("Mumbai Masters")
    new_result(hall)
    games = [f for f in hall.db.query(TournamentMatch).filter_by(status="completed").order_by(TournamentMatch.id) if team.id in (f.team1_id, f.team2_id)]
    from unittest.mock import patch
    with patch.object(N, "MOST", 1):
        words = N.after(hall.db, hall.tour, team, games)
    assert f"{len(games) - 1} earlier: " in words and "Match 7" in words
    # An older match played again tells its own story, not that of the latest one.
    older = N.after(hall.db, hall.tour, team, games[:1])
    step = next(p for p in club.room(hall.db, hall.tour, team)["path"] if p["match"] == games[0].id)
    assert f"Morale {step['morale_was']} → <b>{step['morale']}</b>" in older and f"(now {team.morale})" in older


def test_points_lost_for_a_defeat_count_in_the_place_before(hall):
    from services import tournament_service as TS
    hall.tour.points_loss = -2
    hall.db.commit()
    TS.recompute_standings(hall.db, hall.tour.id)
    before = club.places(hall.db, hall.tour)
    fixture = new_result(hall)
    for team in hall.db.query(TournamentTeam).filter_by(tournament_id=hall.tour.id):
        assert club.place_without(hall.db, hall.tour, team, [fixture]) == before[team.id][0], team.name
