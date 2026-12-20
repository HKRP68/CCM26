"""SQLite integration tests with fresh sessions for every Telegram tap."""
from datetime import datetime, timedelta
import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from database import Base
from models import Match, Player, User
from models_hitfest import HitFestBattle
from models_hitsix import HitSixTournament
from models_rewind import RewindEntry as Entry, RewindGame as Game, RewindNote, RewindClock
from services.rewind import game as G, records, store as S

NOW = G.END - timedelta(hours=2)


@pytest.fixture()
def rooms(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'event.db'}")
    tables = [User, Player, Match, HitFestBattle, HitSixTournament, Game, Entry,
              RewindNote, RewindClock]
    Base.metadata.create_all(engine, tables=[m.__table__ for m in tables])
    sessions = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(S, "get_session", sessions)
    with sessions.begin() as db:
        db.add_all([User(id=i, telegram_id=i * 100, username=f"user{i}")
                    for i in [1, 2, 3]])
        for i in range(1, 41):
            rating = 80 if i <= 20 else 96
            db.add(Player(id=i, name=f"Player {i}", category="Bowler" if i % 2 else "Batsman",
                          rating=rating, country="India", bat_hand="Right", bowl_hand="Right",
                          bowl_style="Fast Bowler", bat_rating=rating, bowl_rating=rating,
                          is_career=i == 40, is_active=i != 39))
    yield sessions
    engine.dispose()


def tap(view, action, tg=100, chat=-1, now=NOW):
    return S.run(S.act, tg, chat, view["id"], view["revision"], action, now)


def complete(view):
    for _ in range(200):
        if view["status"] == "done":
            return view
        g = view["game"]
        idx, role = G.turn(g)
        view = tap(view, "Drive" if role == "shot" else "balanced", g["players"][idx]["tg"])
    pytest.fail("stalled")


def test_gates_and_persisted_revision(rooms):
    for args in [(999, -1, 1, False, NOW), (100, -1, 1, False, G.END),
                 (100, -1, 2, False, G.START), (100, -1, 10, False, NOW),
                 (100, 100, 2, True, NOW), (100, -1, 4, True, NOW)]:
        with pytest.raises(G.RuleError):
            S.run(S.start, *args)
    v = S.run(S.start, 100, -1, 1, False, G.START)
    assert not any(p["id"] in (39, 40) for t in v["game"]["teams"] for p in t)
    for tg, chat in [(200, -1), (100, -5)]:
        with pytest.raises(G.RuleError):
            tap(v, "balanced", tg, chat)
    v2 = tap(v, "rotate")
    with pytest.raises(G.RuleError):
        tap(v, "ultra")
    with pytest.raises(G.RuleError):
        tap(v2, "balanced", now=G.END)
    assert S.run(S.start, 100, 100, 1, False, NOW) == v2
    done = complete(v2)
    assert S.run(S.resume, 100, -1, 1) == done
    assert S.run(records.calendar, 100) == {1: "Set"}
    assert S.run(records.community)["lights"] == 1
    assert S.run(records.leaderboard, 1)[0].metric == done["game"]["innings"][0]["runs"]


def test_two_writers_same_revision(rooms):
    view = S.run(S.start, 100, -1, 6, False, NOW)
    with rooms() as loser:
        row = loser.get(Game, view["id"])
        winner = tap(view, "balanced")
        row.state_json = "{}"
        with pytest.raises(StaleDataError):
            loser.commit()
    assert S.run(S.resume, 100, -1, 6) == json.loads(json.dumps(winner))


@pytest.mark.parametrize("day", (2, 9))
def test_lobby_two_entries_and_one_tree_light(rooms, day):
    wait = S.run(S.start, 100, -1, day, True, NOW)
    for tg, chat, action in [(100, -1, "join"), (200, -2, "join"), (200, -1, "ai")]:
        with pytest.raises(G.RuleError):
            tap(wait, action, tg, chat)
    v = tap(wait, "join", 200)
    with pytest.raises(G.RuleError):
        tap(wait, "join", 300)
    with pytest.raises(G.RuleError):
        tap(v, "cover", 200)
    with pytest.raises(G.RuleError):
        tap(v, "Drive" if day == 2 else "balanced", 200)
    v = tap(v, "cover", 200, now=NOW + timedelta(seconds=91))
    done = complete(v)
    assert S.run(S.resume, 200, -1, day) == done
    with rooms() as db:
        assert len(db.scalars(select(Entry).where(Entry.outcome.isnot(None))).all()) == 2
    assert S.run(records.community)["lights"] == 1
    assert len(S.run(records.hall)) == 2
    assert S.run(records.wrapped, 200, NOW)["days"] == 1


def test_ai_substitution_and_block_duplicate_join(rooms):
    v = S.run(S.start, 100, -1, 2, True, NOW)
    v2 = S.run(S.start, 200, -1, 2, True, NOW)
    with pytest.raises(G.RuleError):
        tap(v, "join", 200)
    assert complete(tap(v, "ai"))["status"] == "done"
    assert tap(v2, "join", 300)["status"] == "live"


def test_restricted_rival_ignores_ai_old_and_cleared(rooms):
    with rooms.begin() as db:
        for i in range(12):
            db.add(Match(user1_id=1 if i else 2, user2_id=1 if not i else 3,
                         completed_at=datetime(2025 if 1 <= i < 4 else 2026, 9, 1),
                         status="completed", winner_id=1, match_type="vsbot" if i > 7 else "cric",
                         end_reason="ended_by_admin" if 4 <= i <= 7 else "completed"))
    v = S.run(S.start, 100, -1, 7, True, NOW)
    assert v["game"]["invite"] == dict(tg=200, name="@user2", played=1)
    with pytest.raises(G.RuleError):
        tap(v, "join", 300)
    v = tap(v, "join", 200)
    assert complete(v)["status"] == "done"


def test_note_is_private_durable_and_only_unsealed_at_final_over(rooms):
    secret = "My <private> memory"
    with pytest.raises(G.RuleError):
        S.run(S.note, 100, 100, secret, NOW)
    complete(S.run(S.start, 100, -1, 1, False, NOW))
    with pytest.raises(G.RuleError):
        S.run(S.note, 100, -1, secret, NOW)
    S.run(S.note, 100, 100, secret, NOW)
    with pytest.raises(G.RuleError):
        S.run(S.note, 100, 100, "changed", NOW)
    v = S.run(S.start, 100, -1, 10, False, NOW)
    reveals = 0
    while v["status"] == "live":
        assert secret not in json.dumps(v)
        if not G.reveal(v["game"]):
            assert secret not in S.run(S.note, 100, 100, "", NOW)
        v = tap(v, "aggressive")
        reveals += v["newly_revealed"]
    assert reveals == 1
    with pytest.raises(G.RuleError):
        S.run(S.note, 100, -1, "", NOW)
    assert secret in S.run(S.note, 100, 100, "", G.END)
    assert secret not in str(S.run(records.wrapped, 100, G.END))
    assert secret not in S.run(S.note, 200, 200, "", G.END)


def test_ten_chapters_no_economy_or_standard_results(rooms):
    for day in G.DAYS:
        complete(S.run(S.start, 100, -1, day, False, NOW))
    profile = S.run(records.wrapped, 100, G.END)
    assert profile["days"] == 10 and profile["final"] != "Unplayed"
    assert S.run(records.community)["lights"] == 10
    assert S.run(records.hall)[0].days == 10
    with rooms() as db:
        assert not db.scalar(select(Match))
        u = db.get(User, 1)
        assert not (u.total_coins or u.total_gems or u.matches_played)
