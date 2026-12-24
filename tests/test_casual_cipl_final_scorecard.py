"""Regression tests for casual Let's Play finalization and the Mini App card."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database
from handlers import cipl_play as cp
from models import Match, MatchScorecard, MatchState, User
from services import match_webapp_service as webapp


@pytest.fixture
def match_case(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{tmp_path / 'finalize.db'}")
    database.Base.metadata.create_all(eng)
    session_factory = sessionmaker(bind=eng)
    monkeypatch.setattr(database, "SessionLocal", session_factory)
    case = {
        "match_id": 42, "chat_id": 555, "mode": "cipl_approach", "is_letsplay": True,
        "overs": 1, "innings": 2, "current_over": 1, "current_ball": 6,
        "inn1_bat_team": "First XI", "bat_team_name": "Chasing XI", "bowl_team_name": "First XI",
        "inn1_overs": "1.0", "inn1_runs": 14, "inn1_wickets": 0, "target": 15,
        "total_runs": 15, "total_wickets": 1, "bat_team_id": 2, "bowl_team_id": 1,
        "inn1_bat_xi": [{"roster_id": 101, "name": "Opening Batter"}],
        "inn1_bat_stats": {"101": {"runs": 14, "balls": 6}},
        "bat_xi": [{"roster_id": 202, "name": "Chasing Batter"}],
        "bat_stats": {"202": {"runs": 15, "balls": 5}},
    }
    with session_factory() as s:
        s.add_all([User(id=1, telegram_id=101), User(id=2, telegram_id=202)])
        s.add(Match(id=42, user1_id=1, user2_id=2, status="active", overs=1, match_type="letsplay"))
        s.add(MatchState(match_id=42, state_json=json.dumps(case)))
        s.commit()

    def increment(session, state):
        session.get(User, 2).matches_played += 1

    def reward(session, *args, **kwargs):
        session.get(User, 2).total_coins += 7
        return 7, 0, 0, 0

    monkeypatch.setattr("services.player_stats_service.persist_player_game_stats", increment)
    monkeypatch.setattr("services.match_rewards.award_match_rewards_core", reward)
    monkeypatch.setattr("services.pitch_stats.record_match", Mock())
    monkeypatch.setattr("services.post_match.process_completed_match", Mock())
    monkeypatch.setattr("services.post_match.announce", AsyncMock())
    monkeypatch.setattr("services.league_records.announce", AsyncMock())
    monkeypatch.setattr("services.tournament_channels.publish_match", AsyncMock())
    monkeypatch.setattr("services.match_recorder.capture_card", Mock())
    monkeypatch.setattr("services.match_recorder.capture_serialized", Mock())
    monkeypatch.setattr(webapp, "_archive_text_scorecard", Mock())
    monkeypatch.setattr(cp, "_ss", AsyncMock())
    monkeypatch.setattr(cp, "_cancel_timer", Mock())
    monkeypatch.setattr(cp, "_delete_prev_over", AsyncMock())
    monkeypatch.setattr(cp, "_send_highlights", AsyncMock())
    monkeypatch.setattr(cp, "_send_match_analysis", AsyncMock())
    monkeypatch.setattr(cp, "_fire_milestones_async", Mock())
    monkeypatch.setattr(cp, "_miniapp_row", Mock(return_value=[]))
    monkeypatch.setattr(cp, "_innings_scorecard", Mock(return_value="Scorecard"))
    monkeypatch.setattr(cp, "_team_user_mentions", Mock(return_value={}))
    monkeypatch.setattr(cp, "_build_cipl_summary_image", Mock(return_value=b"summary"))
    monkeypatch.setattr(cp, "_cipl_potm_select", Mock(return_value=None))
    monkeypatch.setattr(cp, "_schedule_cipl_recovery", Mock())
    ctx = SimpleNamespace(bot_data={}, bot=SimpleNamespace(
        send_message=AsyncMock(return_value=SimpleNamespace(message_id=7)), edit_message_text=AsyncMock()))
    monkeypatch.setattr("services.scorecard_delivery.send_summary_card", AsyncMock(return_value=None))
    yield session_factory, ctx, case
    eng.dispose()


def _verify_completed(session_factory):
    with session_factory() as s:
        match = s.get(Match, 42)
        assert (match.status, match.inn1_runs, match.inn2_runs, match.winner_id) == ("completed", 14, 15, 2)
        assert (s.get(User, 2).matches_played, s.get(User, 2).total_coins) == (1, 7)
        assert s.query(MatchScorecard).filter_by(match_id=42).count() == 1
        card = webapp.load_final_scorecard(s, 42)
        assert [(inn["runs"], inn["batting"][0]["runs"]) for inn in card["innings"]] == [(14, 14), (15, 15)]


@pytest.mark.parametrize("fail", [False, RuntimeError("injected snapshot failure")])
def test_failed_card_write_rolls_back_before_cleanup_and_can_retry(match_case, monkeypatch, fail):
    f, ctx, state = match_case
    real = webapp.save_final_scorecard
    writer = Mock(side_effect=fail) if isinstance(fail, Exception) else Mock(return_value=False)
    monkeypatch.setattr(webapp, "save_final_scorecard", writer)
    asyncio.run(cp._complete_match(ctx, 42, state))
    with f() as s:
        assert s.get(Match, 42).status == "active"
        assert (s.get(User, 2).matches_played, s.get(User, 2).total_coins) == (0, 0)
        assert s.query(MatchState).filter_by(match_id=42).count() == 1
    cp._schedule_cipl_recovery.assert_called_once()
    monkeypatch.setattr(webapp, "save_final_scorecard", real)
    asyncio.run(cp._complete_match(ctx, 42, state))
    _verify_completed(f)

    # A duplicate settlement must not pay or emit the text archive a second time.
    webapp._archive_text_scorecard.assert_called_once()
    asyncio.run(cp._complete_match(ctx, 42, state))
    _verify_completed(f)
    webapp._archive_text_scorecard.assert_called_once()


def test_card_survives_interruption_after_result_commit_and_startup_cleanup(match_case, monkeypatch):
    f, ctx, state = match_case
    from services import scorecard_delivery

    async def simulate_interruption():
        async def blocked_send(*args, **kwargs):
            while True:
                with f() as s:
                    if s.get(Match, 42).status == "completed":
                        break
                await asyncio.sleep(.005)
            raise asyncio.CancelledError
        monkeypatch.setattr(scorecard_delivery, "send_summary_card", blocked_send)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(cp._complete_match(ctx, 42, state), timeout=3)

    asyncio.run(simulate_interruption())
    with f() as s:
        assert s.query(MatchState).filter_by(match_id=42).count() == 1
        assert webapp.restore_active_matches(s)["completed_cleaned"] == 1
    _verify_completed(f)
    with f() as s:
        assert s.query(MatchState).filter_by(match_id=42).count() == 0


def _settle_without_card(f, action):
    with f.begin() as s:
        m = s.get(Match, 42)
        m.status = "completed"
        m.end_reason = "completed"
        m.inn1_runs, m.inn1_wickets, m.inn2_runs, m.inn2_wickets = 14, 0, 15, 1
        m.winner_id, m.loser_id, m.margin_type, m.margin_value = 2, 1, "wickets", 9
        s.get(User, 2).matches_played = 1
        s.get(User, 2).total_coins = 7
        s.query(MatchState).filter_by(match_id=42).one().next_action = action


@pytest.mark.parametrize("finished_pointer", [False, True])
def test_resume_repairs_only_missing_card_before_cleanup(match_case, monkeypatch, finished_pointer):
    f, ctx, state = match_case
    action = cp.A_COMPLETED if finished_pointer else cp.A_PICK_BAT_APPROACH
    _settle_without_card(f, action)
    monkeypatch.setattr(cp, "_gs", AsyncMock(return_value=state))
    monkeypatch.setattr(cp, "_get_next_action", AsyncMock(return_value=action))
    monkeypatch.setattr(cp, "_flush_dirty_locked", AsyncMock())
    complete = AsyncMock()
    monkeypatch.setattr(cp, "_complete_match", complete)
    asyncio.run(cp.cipl_resume(ctx, 42))
    _verify_completed(f)
    with f() as s:
        assert s.query(MatchState).filter_by(match_id=42).count() == 0
    complete.assert_not_awaited()
    webapp._archive_text_scorecard.assert_not_called()


@pytest.mark.parametrize("fail", [False, RuntimeError("save failure")])
def test_startup_keeps_checkpoint_when_legacy_repair_fails(match_case, monkeypatch, fail):
    f, ctx, state = match_case
    _settle_without_card(f, cp.A_PICK_BAT_APPROACH)
    original = webapp.save_final_scorecard
    writer = Mock(side_effect=fail) if isinstance(fail, Exception) else Mock(return_value=False)
    monkeypatch.setattr(webapp, "save_final_scorecard", writer)
    with f() as s:
        assert webapp.restore_active_matches(s)["completed_cleaned"] == 0
    with f() as s:
        assert s.query(MatchState).filter_by(match_id=42).count() == 1
        assert webapp.load_final_scorecard(s, 42) is None
    monkeypatch.setattr(webapp, "save_final_scorecard", original)
    with f() as s:
        assert webapp.restore_active_matches(s)["completed_cleaned"] == 1
    _verify_completed(f)
    webapp._archive_text_scorecard.assert_not_called()


def test_startup_preserves_checkpoint_if_its_totals_disagree(match_case, monkeypatch):
    f, ctx, state = match_case
    _settle_without_card(f, cp.A_PICK_BAT_APPROACH)
    with f.begin() as s:
        s.get(Match, 42).inn2_runs = 16
    with f() as s:
        assert webapp.restore_active_matches(s)["completed_cleaned"] == 0
    with f() as s:
        assert s.query(MatchState).filter_by(match_id=42).count() == 1
        assert webapp.load_final_scorecard(s, 42) is None
