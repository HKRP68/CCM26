from types import SimpleNamespace
from handlers.match_focus import player_ids, allowed_sender, _control_command

def message(uid, sender_chat=None, text=None):
    return SimpleNamespace(from_user=SimpleNamespace(id=uid), sender_chat=sender_chat, text=text)

def test_only_current_players_allowed():
    users = player_ids({"bat_user_tg": 101, "bowl_user_tg": 202})
    assert allowed_sender(message(101), users)
    assert allowed_sender(message(202), users)
    assert not allowed_sender(message(303), users)
    assert not allowed_sender(message(101, object()), users)

def test_handover_changes_allowlist():
    users = player_ids({"bat_user_tg": 303, "bowl_user_tg": 202})
    assert not allowed_sender(message(101), users)
    assert allowed_sender(message(303), users)

def test_emergency_command_exact_and_bot_target():
    assert _control_command(message(1, text="/tfocus off"), "cmu") == "off"
    assert _control_command(message(1, text="/matchfocus@cmu off"), "cmu") == "off"
    assert _control_command(message(1, text="/matchfocus@other off"), "cmu") is None
    assert _control_command(message(1, text="/matchfocus off extra"), "cmu") is None


def test_legacy_string_user_ids():
    assert player_ids({"bat_user_tg": "101", "bowl_user_tg": 202}) == {101,202}


def test_permission_error_not_generic_bad_request():
    from telegram.error import BadRequest, NetworkError, Forbidden
    from handlers.match_focus import _permission_error
    assert _permission_error(BadRequest("Not enough rights to delete messages"))
    assert _permission_error(Forbidden("Bot was kicked"))
    assert not _permission_error(BadRequest("Message can't be deleted"))
    assert not _permission_error(NetworkError("Timed out"))
