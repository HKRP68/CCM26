"""``/api/match`` itself with a Test: the poll, and every way to act on the match."""

import hashlib
import hmac
import json
import time
from types import SimpleNamespace as NS
from urllib.parse import urlencode

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from services import mtest_match as M
from tests.test_mtest_match import new, over

TG = (987701, 987702)
TOKEN = "123456789:" + "A" * 35


def signed(tg):
    """``initData`` as Telegram signs it for this user."""
    data = {"auth_date": str(int(time.time())), "query_id": "q", "user": json.dumps({"id": tg})}
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    return urlencode({**data, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    import admin
    import database
    from models import Match, MatchState, User
    from services import match_state_store as store, match_webapp_access as access
    from services import subscription_service
    monkeypatch.setattr(admin, "_user_has_autoplay", lambda *a, **kw: True)
    monkeypatch.setattr(subscription_service, "has_autoplay", lambda *a, **kw: True)
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    for module in (admin, database, store):
        if hasattr(module, "get_session"):
            monkeypatch.setattr(module, "get_session", factory)
    with factory() as db:
        users = [User(telegram_id=tg, first_name=f"Captain {i}") for i, tg in enumerate(TG)]
        db.add_all(users)
        db.flush()
        match = Match(user1_id=users[0].id, user2_id=users[1].id, status="active",
                      match_type="mtest")
        db.add(match)
        db.commit()
        mid, ids = match.id, [u.id for u in users]
    state = new("classic")
    state.update(match_id=mid, desk={"marker": "secret_desk"})
    for team, uid, tg in zip(state["teams"], ids, TG):
        team.update(user_id=uid, user_tg=tg)
    M.start_innings(state)
    over(state)
    state["view"]["bowling_approach"] = "secret_plan"
    access.save_state(mid, state, next_action="PICK_BAT_APPROACH")
    admin.app.config["TESTING"] = True
    client = admin.app.test_client()

    def call(method, path, tg=TG[0], **body):
        response = getattr(client, method)(
            path, headers={"Authorization": "tma " + signed(tg)} if tg else {},
            **({"json": body} if method == "post" else {}))
        return NS(status=response.status_code, text=response.get_data(as_text=True))

    yield NS(call=call, mid=mid, ids=ids, factory=factory, Match=Match, MatchState=MatchState)
    access._store.cleanup_state(access._DummyCtx(), mid)
    engine.dispose()


def test_the_poll_sends_the_page_to_captains_and_guests(api):
    for tg in (*TG, 555):
        got = api.call("get", f"/api/match?matchId={api.mid}", tg)
        assert got.status == 200, got.text
        sent = json.loads(got.text)
        assert sent["testMatch"]["innings"][0]["live"]
        assert "secret_" not in got.text and "eventGifs" not in sent
    assert api.call("get", f"/api/match?matchId={api.mid}", None).status == 401


@pytest.mark.parametrize("path", (
    "/api/match/action", "/api/match/select-players", "/api/match/innings-break/continue",
    "/api/match/impact-player", "/api/match/autoplay", "/api/match/autoplay-status",
    "/api/webapp/match/state", "/api/webapp/match/select-openers",
    "/api/webapp/match/select-bowler", "/api/webapp/match/ready", "/api/webapp/match/deliver",
    "/api/webapp/match/play-shot", "/api/webapp/match/new-bowler", "/api/webapp/match/abandon",
    "/api/webapp/match/scorecard", "/api/webapp/match/bowling-options",
    "/api/webapp/match/new-bowler-options"))
def test_nothing_can_be_played_settled_or_spied_on(api, path):
    with api.factory() as db:
        before = db.query(api.MatchState).one().state_json
    for kind in ("select_delivery", "select_shot", "pick_bowler"):
        got = api.call("post", path, match_id=api.mid, matchId=api.mid, userId=api.ids[0],
                       type=kind, active=True, shot_index=1, action={"index": 0, "delivery": "x"},
                       striker_rid=1, non_striker_rid=2, bowler_rid=101)
        assert "secret_" not in got.text
        assert got.status < 500 and "init_data" not in got.text, got.text
    got = api.call("get", f"/api/match/state?matchId={api.mid}&userId={api.ids[1]}", TG[1])
    assert "secret_" not in got.text and got.status < 500
    with api.factory() as db:
        assert db.get(api.Match, api.mid).status == "active"
        assert db.query(api.MatchState).one().state_json == before


@pytest.mark.parametrize("match_type, status", [
    ("mtest", "paused"), ("mtest", "active"), ("mtest", "completed"),
    ("letsplay", "paused"), ("letsplay", "completed"), ("letsplay", "abandoned")])
def test_the_mini_app_cannot_start_a_saved_or_finished_match_over(api, match_type, status):
    from models import Player, UserRoster
    from services import match_webapp_access as access
    access._store.cleanup_state(access._DummyCtx(), api.mid)      # what /pause leaves behind
    with api.factory() as db:
        for uid in api.ids:
            for i in range(11):
                player = Player(name=f"P{uid}-{i}", rating=80, category="All-rounder", country="India",
                                bat_rating=80, bowl_rating=80, bowl_style="Fast",
                                bowl_hand="Right", bat_hand="Right")
                db.add(player)
                db.flush()
                db.add(UserRoster(user_id=uid, player_id=player.id, order_position=i + 1))
        match = db.get(api.Match, api.mid)
        match.match_type, match.status, match.overs = match_type, status, 5
        match.batting_first_id, match.bowling_first_id = api.ids
        db.commit()
    reply = api.call("post", "/api/webapp/match/init", match_id=api.mid)
    assert reply.status == 400 and "chat" in reply.text
    assert access.get_state(api.mid) is None
    with api.factory() as db:
        assert db.get(api.Match, api.mid).status == status
