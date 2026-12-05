"""The claim card's Release button preserves overlapping roster sale credits."""

from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from handlers import claim
from handlers.release import _do_release
from models import ActivityLog, Player, User, UserRoster, UserStats
from services import login_streak_service
from utils.idempotency import release


class ClaimReleaseBalanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_release_preserves_roster_sales_committed_during_telegram_edit(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        engine = create_engine(f"sqlite:///{scratch.name}/wallet.db")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False)

        user_id, telegram_id, barnwell_id = 67, 70421, 33
        with Session() as session:
            session.add(User(id=user_id, telegram_id=telegram_id, total_coins=908_590,
                             total_gems=0, roster_count=2))
            for player_id, name, rating, country in (
                (31, "Dewald Brevis", 83, "South Africa"),
                (32, "Ajit Agarkar", 88, "India"),
                (barnwell_id, "Chris Barnwell", 63, "West Indies"),
            ):
                session.add(Player(id=player_id, name=name, rating=rating, country=country,
                                   category="All Rounder", bat_hand="Right", bowl_hand="Right",
                                   bowl_style="Medium"))
            session.add_all([
                UserRoster(user_id=user_id, player_id=31, order_position=1),
                UserRoster(user_id=user_id, player_id=32, order_position=2),
                UserStats(user_id=user_id, login_streak=4,
                          last_login_date=login_streak_service._today()),
            ])
            session.commit()

        def finish_roster_release(**kwargs):
            with Session() as session:
                entries = (session.query(UserRoster, Player).join(Player)
                           .filter(UserRoster.user_id == user_id)
                           .order_by(UserRoster.order_position).all())
                result = _do_release(session, session.get(User, user_id), entries)
                self.assertEqual(result["total_coins"], 823_900)
                session.commit()

        self.addCleanup(release, f"claim_{user_id}_{barnwell_id}")
        query = SimpleNamespace(
            data=f"release_{barnwell_id}_{user_id}_1815",
            from_user=SimpleNamespace(id=telegram_id, username=None, first_name="Tester"),
            message=SimpleNamespace(chat_id=telegram_id, message_id=1),
            answer=AsyncMock(),
            edit_message_reply_markup=AsyncMock(side_effect=finish_roster_release),
        )
        with patch.object(claim, "get_session", Session), patch.object(claim, "_update_claim", AsyncMock()):
            await claim.release_callback(SimpleNamespace(callback_query=query),
                                         SimpleNamespace(job_queue=None))
        query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)

        with Session() as session:
            result = login_streak_service.claim_login_reward(
                session, session.get(User, user_id), session.get(UserStats, user_id))
            self.assertTrue(result["ok"])
            session.commit()
            rows = session.query(ActivityLog).order_by(ActivityLog.id).all()
            self.assertEqual([(row.action, row.coins_change, row.coins_balance_after) for row in rows], [
                ("release", 133_650, 1_042_240),
                ("release", 690_250, 1_732_490),
                ("release", 1_815, 1_734_305),
                ("login_reward", 750, 1_735_055),
            ])
            self.assertEqual(session.get(User, user_id).total_coins, 1_735_055)
