from handlers import hitfest as H
from services import hitfest_lock as L
from types import SimpleNamespace
from unittest.mock import MagicMock
import json


def test_hitfest_available_in_every_group_independently(monkeypatch):
    from services import gc_gate, community_config_service
    monkeypatch.setenv("HITFEST_ENABLED", "1")
    monkeypatch.setattr(gc_gate, "official_group_id", lambda: -100123)
    monkeypatch.setattr(community_config_service, "is_enabled", lambda: False)
    assert H.allowed(-100123)
    assert H.allowed(-100456)
    assert H.allowed(-789)
    assert not H.allowed(12345)
    assert not H.allowed(None)
    monkeypatch.setenv("HITFEST_ENABLED", "0")
    assert not H.allowed(-100123)
    assert not H.allowed(-100456)


def test_user_reservation_searches_other_groups(monkeypatch):
    rows = [SimpleNamespace(id=1, chat_id=-111, state_json=json.dumps({"players":[{"user":10}]})),
            SimpleNamespace(id=2, chat_id=-222, state_json=json.dumps({"players":[{"user":20}]}))]
    monkeypatch.setattr(L, "_live_battles", lambda s: rows)
    session = MagicMock()
    session.get_bind.return_value.dialect.name = "sqlite"
    assert L.active_battle_for_user(session, 20) is rows[1]
    assert L.active_battle_for_user(session, 10) is rows[0]
    assert L.active_battle_for_user(session, 30) is None
