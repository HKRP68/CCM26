"""Regression coverage for polling ownership and inaccessible chat recovery."""
from sqlalchemy import create_engine
from telegram.error import BadRequest, Forbidden, NetworkError

from services.polling_lease import PollingLease
from handlers.cipl_play import _flag_chat_unreachable, _permanent_chat_error


def test_polling_lease_exclusive_per_token(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "leases.db"))
    first = PollingLease("token-a", engine)
    duplicate = PollingLease("token-a", engine)
    independent = PollingLease("token-b", engine)
    try:
        assert first.acquire(wait=0)
        assert not duplicate.acquire(wait=0)
        assert independent.acquire(wait=0)
        assert first.renew()
        duplicate.close()  # cannot release another process's lease
        assert first.renew()
        first.close()
        duplicate = PollingLease('token-a', engine)
        assert duplicate.acquire(wait=0)
    finally:
        first.close()
        duplicate.close()
        independent.close()
        engine.dispose()


def test_chat_error_distinguishes_permanent_and_transient():
    assert _permanent_chat_error(BadRequest("Chat not found"))
    assert _permanent_chat_error(Forbidden("Bot was kicked from the group chat"))
    assert not _permanent_chat_error(BadRequest("Message to edit not found"))
    assert not _permanent_chat_error(NetworkError("Timed out"))
    state = {"chat_id": -123}
    assert _flag_chat_unreachable(state, BadRequest("Chat not found"))
    assert state["recovery_quarantine"]["chat_id"] == -123
    app_state = {"chat_id": -123, "played_via": "webapp"}
    assert not _flag_chat_unreachable(app_state, BadRequest("Chat not found"))
    assert "recovery_quarantine" not in app_state


def test_quarantine_and_web_only_states_are_not_heartbeat_work():
    from services.match_heartbeat import _eligible_state

    assert _eligible_state('{"mode":"cipl_approach"}')
    assert _eligible_state('{"mode":"cipl_approach","recovery_quarantine":{"reason":"chat_unreachable"}}') is None
    assert _eligible_state('{"played_via":"webapp","mode":"cipl_approach"}') is None
    assert _eligible_state('not JSON') is None
    assert _eligible_state('[]') is None
