"""Match Ready: the ticks, the two messages of a day, /ready, the Mini App's address and the website's list."""
import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from telegram.error import Forbidden

from test_home_ground import THREE, ground  # noqa: F401  (fixtures)
from test_team_sheet import ELEVEN, FIVE, empty, world  # noqa: F401
from test_team_sheet_hq import Asked
from test_stats_club import Private
from handlers import stats_bot as S, stats_club as H
from models import Tournament, TournamentMatch as F, TournamentChannelPost as Note
from services import match_days as M, match_ready as R, team_captain, team_sheet as T
from services.stats_hub import owner_news as N, ready_news as D
from test_stats_hub import TOKEN, signed

DAY1 = datetime(2027, 1, 1) - timedelta(minutes=330)        # midnight in India


def ist(hour, minute=0, day=1):
    return DAY1 + timedelta(days=day - 1, hours=hour, minutes=minute)


@pytest.fixture
def camp(ground):  # noqa: F811
    """Alpha plays its matches at home, by match days from 1 January."""
    db = ground.db
    M.configure(db, ground.tour, DAY1, rounds_per_day=1, now=DAY1 - timedelta(days=2))
    ground.tour.status = "active"
    # Alpha meets Bravo on day 1: these two have squads.
    ours = {t.id for t in ground.teams}
    day = next(f.match_day for f in M.fixtures(db, ground.tour) if {f.team1_id, f.team2_id} == ours)
    opens = {f.match_day: f.opens_at for f in M.fixtures(db, ground.tour)}
    for f in M.fixtures(db, ground.tour):
        f.match_day = {1: day, day: 1}.get(f.match_day, f.match_day)
        f.opens_at = opens[f.match_day]
    db.commit()
    ground.at = ist(8)

    def board(team=None, **more):
        db.expire_all()
        return R.board(db, ground.tour, team or ground.team, ground.at, **more)

    def lead(name):
        team_captain.choose(db, ground.tour, ground.team, ground.men[name].id)
        db.expire_all()
    ground.board, ground.lead = board, lead
    ground.lacks = lambda team=None: [i["key"] for i in R.missing(board(team))]
    ground.games = lambda day: db.query(F).filter(F.match_day == day, (F.team1_id == ground.team.id) | (F.team2_id == ground.team.id)).all()

    def finish():
        ground.set()
        ground.save()
        ground.lead("Bat 1")
        for f in ground.home():
            f.ground_slot, f.pitch_type = 1, THREE[1]
        db.commit()
    ground.finish = finish
    ground.bot, ground.clock = Private(), 0.0
    ground.where = SimpleNamespace(bot=ground.bot, application=SimpleNamespace(bot_data=dict(stats_site="https://hq.example.com", stats_main_app=True)))
    ground.desk = D.ReadyDesk(clock=lambda: ground.clock, now=lambda: ground.at)

    def look(seconds=D.AGAIN):
        ground.clock += seconds
        asyncio.run(ground.desk.look(ground.where))
        said, ground.bot.sent = ground.bot.sent, []
        return {person: words for person, words, _keys in said}
    ground.look = look
    return ground


# ── The ticks ────────────────────────────────────────────────────────

def test_nothing_done_yet_and_then_everything(camp):
    now = camp.board()
    assert now["day"] == 1 and now["open"] and not now["ready"] and now["games"][0]["at"] == "home"
    assert camp.lacks() == ["xi", "captain", "pitch"] and now["of"] == 3
    camp.set()
    assert "Not chosen" in R.missing(camp.board())[-1]["words"]
    camp.finish()
    now = camp.board()
    assert now["ready"] and now["done"] == now["of"] == 4 and not R.missing(now)
    assert [i["key"] for i in now["items"] if i["ok"] is None] == ["bowl"]           # the same eleven is a choice, not a fault


def test_an_injury_takes_the_tick_away_and_is_said_once(camp):
    camp.finish()
    camp.hurt("Bat 2")
    [lack] = R.missing(camp.board())
    assert lack["key"] == "fit" and "Bat 2" in lack["words"] and lack["go"] == "xi"
    T.set_right(camp.db, camp.tour, camp.team)
    camp.db.commit()
    assert camp.board()["ready"]


def test_the_captain_must_be_in_both_elevens(camp):
    camp.finish()
    camp.lead("Bat 4")
    camp.save(["Bowl 6" if n == "Bat 4" else n for n in ELEVEN], ["Bat 4" if n == "Bowl 6" else n for n in FIVE], plan=T.BOWL)
    [lack] = R.missing(camp.board())
    assert lack["key"] == "captain" and "not in your Bowl First XI" in lack["words"]


def test_the_visitors_are_not_asked_for_a_pitch(camp):
    game = camp.board(camp.team)["games"][0]
    foe = camp.db.get(type(camp.team), game["vs_id"])
    now = camp.board(foe)
    assert now["games"][0]["at"] == "away" and "pitch" not in [i["key"] for i in now["items"]]


def test_which_matches_count(camp):
    first, second = camp.games(1)[0], camp.games(2)[0]
    camp.at = ist(20, day=1) - timedelta(days=2)
    before = camp.board()
    assert (before["day"], before["open"], [g["id"] for g in before["games"]]) == (1, False, [first.id])
    camp.at = ist(9, day=2)                                 # yesterday's match can still be played today
    assert [g["id"] for g in camp.board()["games"]] == [first.id, second.id]
    first.status = second.status = "completed"
    camp.db.commit()
    assert camp.board()["day"] == 3 and not camp.board()["open"]
    camp.db.query(F).update({"status": "completed"})
    camp.db.commit()
    assert camp.board() is None


def test_without_match_days_it_is_the_next_match(ground):  # noqa: F811
    now = R.board(ground.db, ground.tour, ground.team)
    assert now["day"] is None and len(now["games"]) == 1
    ground.tour.status = "completed"
    assert R.board(ground.db, ground.tour, ground.team) is None


# ── The opponent ─────────────────────────────────────────────────────

def test_the_opponent_from_public_figures_only(camp):
    foe = camp.db.get(type(camp.team), camp.board()["games"][0]["vs_id"])
    seen = camp.board(scout=True)["games"][0]["scout"]
    assert seen["form"] == [] and "rated" in seen["man"] and seen["pitches"] == []
    guest = R.board(camp.db, camp.tour, foe, camp.at, scout=True)["games"][0]
    assert guest["scout"]["pitches"] and "XI" not in json.dumps(guest)      # the types of the three pitches are on the team's page


# ── The hours ────────────────────────────────────────────────────────

@pytest.mark.parametrize("opens, closes, first, last", [
    (ist(0), ist(0, day=2), ist(8), ist(18)),
    (ist(10), ist(10, day=2), ist(10), ist(22)),                # 04:00 is night: the evening before
    (ist(6), ist(6, day=2), ist(8), ist(22)),
    (ist(12), ist(12, day=2), ist(12), ist(22)),
    (ist(18), ist(23), ist(18), None),                          # too short for a second one
    (ist(1), ist(9), ist(1), None),
    (ist(23), ist(0, day=3), ist(8, day=2), ist(18, day=2)),    # it opened early, late in the evening
])
def test_no_message_at_night(opens, closes, first, last):
    day = SimpleNamespace(opens_at=opens, closes_at=closes)
    assert R.times(day) == (first, last)


# ── The messages ─────────────────────────────────────────────────────

def test_the_morning_message_goes_to_everybody_once(camp):
    camp.at = ist(7, 59)
    assert camp.look() == {}
    camp.at = ist(8)
    said = camp.look()
    assert {camp.owner, camp.rival} <= set(said)
    words = said[camp.owner]
    for part in ("Day 1", "🏠 home", "Match Ready: 0 of 3", "❌ Bat First XI: Not saved", "/teamsheet", "/skipper", "/ground", "Watch out for"):
        assert part in words, (part, words)
    assert "🏠 home" not in said[camp.rival] or "✈️ away" not in said[camp.rival]
    assert camp.look() == {} and D.ReadyDesk(clock=lambda: 0, now=lambda: camp.at)._todo(camp.tour.id) == []        # nor after a restart


def test_the_evening_message_only_where_something_is_missing(camp):
    camp.finish()
    assert "You are Match Ready" in camp.look()[camp.owner]
    camp.at = ist(18)
    said = camp.look()
    assert camp.owner not in said and "Still missing" in said[camp.rival] and "ends in 6h" in said[camp.rival] and "✅" not in said[camp.rival]
    camp.hurt("Bat 1")                                          # hurt after the message, still in the team
    words = camp.look()[camp.owner]
    assert "Bat 1" in words and camp.look() == {}


def test_nobody_is_reminded_of_matches_that_are_over(camp):
    camp.db.query(F).filter(F.match_day == 1).update({"status": "completed"})
    camp.db.commit()
    assert camp.look() == {}
    camp.at = ist(18)
    assert camp.look() == {}


def test_off_blocked_and_switched_off(camp):
    N.choose(camp.owner, N.OFF)
    camp.bot.trouble = {camp.rival: Forbidden("bot can't initiate conversation with a user")}
    said = camp.look()
    assert camp.owner not in said and camp.rival not in said and N.wants(camp.rival) == N.BLOCKED
    camp.bot.trouble = {}
    N.reached(camp.rival)                                       # they pressed Start: it comes at the next look
    assert camp.rival in camp.look(1)
    N.switch_tournament(camp.tour.id, False)
    N.choose(camp.owner, N.ON)
    assert camp.look() == {}
    N.switch_tournament(camp.tour.id, True)
    camp.tour.status = "paused"
    camp.db.commit()
    assert camp.look() == {}


def test_the_note_of_a_message_holds_no_words(camp):
    camp.look()
    camp.db.expire_all()
    notes = camp.db.query(Note).filter_by(kind=N.KIND).all()
    assert notes and all(n.event_key.startswith("ready:1:") and n.caption == "" and n.status == "hq_sent" for n in notes)


# ── /ready and the Mini App ──────────────────────────────────────────

def test_the_command_is_for_the_owner_in_private(camp, monkeypatch):
    board = R.board                                             # the evening before Day 1, whatever day it really is
    monkeypatch.setattr(R, "board", lambda *args, **more: board(*args, **{"now": ist(-5), **more}))
    html, _keys = Asked(camp.owner, text="/ready").run(H.ready)
    assert "Alpha: Match Ready" in html and "0 of 3" in html and "/teamsheet" in html and "opens" in html
    camp.finish()
    html, _keys = Asked(camp.owner, text="/start ready").run(S.start)
    assert "You are Match Ready" in html and "same as Bat First XI" in html
    asked = Asked(camp.owner, chat="supergroup", text="/ready")
    asked.run(H.ready)
    assert not asked.cards and asked.sent.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url == "https://t.me/HQBot?start=ready"
    html, _keys = Asked(999, text="/ready").run(H.ready)
    assert "run a team in" in html and "Alpha" not in html


def test_only_the_owner_can_ask_the_address(camp):
    from services.stats_hub.web import create_app
    web, where = create_app(TOKEN).test_client(), f"/api/me/ready/{camp.tour.id}/{camp.team.id}"
    head = lambda user: {"Authorization": "tma " + signed(user, TOKEN)}
    mine = web.get(where, headers=head(camp.owner))
    assert mine.status_code == 200 and mine.headers["Cache-Control"] == "private, no-store" and mine.json["ready"]["of"] == 3 and mine.json["ready"]["games"][0]["scout"]["man"]
    for reply in (web.get(where, headers=head(camp.rival)), web.get(where)):
        assert reply.status_code == 403 and "ready" not in reply.json
    assert web.post(where, headers=head(camp.owner)).status_code == 405
    camp.db.get(Tournament, camp.tour.id).status = "completed"
    camp.db.commit()
    assert web.get(where, headers=head(camp.owner)).json == {"ready": None}


def test_the_card_draws_from_real_answers(camp):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    before = camp.board(scout=True)
    camp.finish()
    data = json.dumps(dict(before=before, after=camp.board(scout=True), id=camp.team.id), default=str)
    done = subprocess.run([node, str(Path(__file__).with_name("statshub_ready_ui_test.cjs"))], input=data, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr


# ── The website ──────────────────────────────────────────────────────

def test_the_admins_list_has_the_ones_to_remind_first(camp):
    camp.finish()
    found = R.overview(camp.db, camp.tour, camp.at)
    assert (found["ready"], found["of"]) == (1, 4) and found["teams"][-1]["team"].id == camp.team.id and found["teams"][0]["missing"]
