import os
from types import SimpleNamespace
from unittest.mock import patch

from services import commentary_worker_supervisor as S
from services import tournament_commentary as T


def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("CMU_CONTEXT_COMMENTARY_V2", "1")
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    monkeypatch.delenv("CMU_COMMENTARY_AUTOSTART", raising=False)
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", str(tmp_path / "nested" / "jobs.sqlite"))
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key")
    monkeypatch.setenv("CMU_COMMENTARY_MODEL", "mock-model")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)


def test_auto_start_uses_existing_configuration(monkeypatch, tmp_path):
    configured(monkeypatch, tmp_path)
    sentinel = object()
    with patch.object(S.Supervisor, "start", return_value=sentinel) as start:
        assert S.start() is sentinel
        start.assert_called_once()
    assert (tmp_path / "nested").is_dir()
    monkeypatch.delenv("OPENAI_API_KEY")
    assert S.start() is None


def test_autostart_optional_off(monkeypatch, tmp_path):
    configured(monkeypatch, tmp_path)
    monkeypatch.setenv("CMU_COMMENTARY_AUTOSTART", "0")
    assert S.start() is None


def test_exclusive_queue_lock(tmp_path):
    import pytest
    pytest.importorskip("fcntl")
    path = str(tmp_path / "jobs.sqlite")
    with T.worker_lock(path) as first:
        assert first
        with T.worker_lock(path) as second:
            assert not second
    with T.worker_lock(path) as again:
        assert again


def test_worker_parent_liveness(monkeypatch):
    monkeypatch.delenv("CMU_COMMENTARY_PARENT_PID", raising=False)
    assert T.parent_alive()
    monkeypatch.setenv("CMU_COMMENTARY_PARENT_PID", str(os.getppid()))
    assert T.parent_alive()
    monkeypatch.setenv("CMU_COMMENTARY_PARENT_PID", "-1")
    assert not T.parent_alive()
