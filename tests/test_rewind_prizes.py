"""Award the real pack inventory from a frozen, completed-chapter ranking."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select

from models import Pack, UnopenedPack, User
from models_rewind import (RewindEntry as Entry, RewindGame as Game,
                           RewindPrize as Prize, RewindPrizeSettlement as Settlement)
from services.rewind import game as G, prizes as P, store as S, views as V
from test_rewind_store import rooms  # noqa: F401

CLOSE = G.END + timedelta(minutes=5)


@pytest.fixture
def entrants(rooms):
    with rooms.begin() as db:
        for cls in (Pack, UnopenedPack, Prize, Settlement):
            cls.__table__.create(db.get_bind(), checkfirst=True)
        for i in range(1, 15):
            tg = 1000 + i
            db.add(User(telegram_id=tg, username=f"captain{i}", is_banned=i == 13))
            for day in range(1, 11 if i != 14 else 10):
                # Captain 1–12 each win nine matches with descending targets.
                # 13 is banned, 14 has only nine entries.
                row = Game(day=day, chat_id=tg, changed_at=int(G.END.timestamp())-i,
                           status="done", state_json="{}")
                db.add(row)
                db.flush()
                db.add(Entry(tg=tg, day=day, game_id=row.id, name=f"captain{i}",
                             outcome="Set" if day == 1 else "Won", metric=100-i, runs=100-i))
        for slot, name in [(4, "Legend Pack"), (5, "Ultimate Legend Pack")]:
            db.add(Pack(slot_number=slot, name=name))
    return rooms


def test_prizes_and_missing_mixed_pack(entrants):
    frozen, board = S.run(P.board)
    assert not frozen
    assert [r[4] for r in board] == ["Ultimate Legend Pack"]*3+["Legend Pack"]*5+["Mixed Pack"]*2
    assert board[0][1] == "captain1" and board[-1][1] == "captain10"
    assert len(V.prizes(1001, frozen, board, G.END).html) < 3800
    assert S.run(P.settle, G.END) == []
    with entrants() as db:
        assert not db.get(Settlement, 1)
    assert S.run(P.settle, CLOSE) == list(range(1,9))
    assert S.run(P.settle, CLOSE) == []
    with entrants.begin() as db:
        assert db.query(UnopenedPack).count() == 8
        first = db.get(Prize, 1)
        db.delete(db.get(UnopenedPack, first.inventory_id))  # player opened reward
        db.add(Pack(slot_number=6, name="Mixed Pack"))
        db.get(User, db.scalar(select(User.id).where(User.telegram_id == 1011))).is_banned = True
    assert S.run(P.settle, CLOSE) == [9,10]
    assert S.run(P.settle, CLOSE) == []
    with entrants() as db:
        assert db.query(UnopenedPack).count() == 9
        assert db.query(Prize).filter(Prize.paid_at.isnot(None)).count() == 10
        assert {p.source for p in db.query(UnopenedPack)} == {"rewind_2026"}
        assert all(not u.total_coins and not u.total_gems for u in db.query(User))
    assert S.run(P.board)[0]


def test_wins_first_and_ties(entrants):
    with entrants.begin() as db:
        db.get(Entry, (1001, 2)).outcome = "Lost"
        db.get(Entry, (1003, 10)).metric = db.get(Entry, (1002, 10)).metric
    result = S.run(P.standings)
    # Captain 3 finished sooner than captain 2, who has the same wins and target.
    assert result[0].tg == 1003
    assert result[1].tg == 1002
    assert 1001 not in [r.tg for r in result]
    assert all(r.tg not in (1013, 1014) for r in result)


def test_concurrent_payout_is_once(entrants):
    with entrants.begin() as db:
        db.add(Pack(slot_number=6, name="Mixed Pack"))
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: S.run(P.settle, CLOSE), range(4)))
    assert sum(map(len, results)) == 10
    with entrants() as db:
        assert db.query(UnopenedPack).count() == 10
        assert db.query(Prize).count() == 10


def test_ambiguous_pack_remains_pending(entrants):
    with entrants.begin() as db:
        db.add_all([Pack(slot_number=6, name="Mixed Pack"),
                    Pack(slot_number=7, name=" mixed pack ")])
    assert S.run(P.settle, CLOSE) == list(range(1,9))
    assert S.run(P.settle, CLOSE) == []


def test_settled_only_after_all_rewards(entrants):
    assert not S.run(P.settled)
    S.run(P.settle, CLOSE)
    assert not S.run(P.settled)
    with entrants.begin() as db:
        db.add(Pack(slot_number=6, name="Mixed Pack"))
    S.run(P.settle, CLOSE)
    assert S.run(P.settled)


async def test_prize_command(entrants):
    from handlers import rewind as H
    from test_rewind_telegram import _update, _context
    update = _update(tg=1001)
    await H.command(update, _context("prizes"))
    text = update.effective_message.reply_text.await_args.args[0]
    assert "Ultimate Legend Pack" in text and "Mixed Pack" in text
    assert H._callback("rw26:prizes:1001:0", 1001) == ("prizes", 0)


async def test_frozen_prize_command_pending_then_paid(entrants, monkeypatch):
    from handlers import rewind as H
    from test_rewind_telegram import _update, _context
    monkeypatch.setattr(H, "_now", lambda: CLOSE)
    assert S.run(P.settle, CLOSE) == list(range(1, 9))
    update = _update(tg=1009)
    await H.command(update, _context("prizes"))
    text = update.effective_message.reply_text.await_args.args[0]
    assert "Mixed Pack (pending)" in text
    assert "Some prizes are still pending." in text
    assert "Open paid prizes using /openpack." in text
    assert "Awarded to pack inventory." not in text
    with entrants.begin() as db:
        db.add(Pack(slot_number=6, name="Mixed Pack"))
    assert S.run(P.settle, CLOSE) == [9, 10]
    update = _update(tg=1009)
    await H.command(update, _context("prizes"))
    text = update.effective_message.reply_text.await_args.args[0]
    assert "Some prizes are still pending." not in text
    assert "Awarded to pack inventory." in text
    assert "Open paid prizes using /openpack." in text


@pytest.mark.parametrize("rows", [[], [(1, "Captain", 9, 25, "Ultimate Legend Pack", False)]])
def test_frozen_prize_board_without_paid_winners(rows):
    card = V.prizes(1001, True, rows, CLOSE)
    assert "/openpack" not in card.html
    assert "Awarded to pack inventory." not in card.html
    assert ("Some prizes are still pending." in card.html) == bool(rows)
