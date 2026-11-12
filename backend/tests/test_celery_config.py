"""Configuration checks without broker connections."""

import pytest
from celery import Celery

from app import config
from app.celery_app import celery_app, celery_settings, reset_database_pool


@pytest.mark.parametrize("url", ["redis://localhost:6379/0", "rediss://user:secret@host:6380/1"])
def test_redis_url_is_broker_and_result_backend(monkeypatch, url):
    monkeypatch.setenv("REDIS_URL", url)
    settings = celery_settings()
    assert settings["broker_url"] == settings["result_backend"] == url
    assert settings["accept_content"] == ["json"]
    assert settings["task_publish_retry"] is False
    assert settings["result_backend_transport_options"]["retry_policy"]["max_retries"] == 0
    assert "app.reviews.tasks" in celery_app.conf.include
    # Verify the lazy defaults actually configure Celery, not just the helper.
    isolated = Celery("test-reviewpilot", set_as_current=False)
    isolated.add_defaults(celery_settings)
    assert isolated.conf.broker_url == isolated.conf.result_backend == url
    isolated.close()


@pytest.mark.parametrize("url", ["", "https://user:secret@host", "redis://", "redis://host:bad"])
def test_missing_invalid_redis_url_fails_safely(monkeypatch, url):
    monkeypatch.setattr(config, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("REDIS_URL", url)
    with pytest.raises(ValueError, match="REDIS_URL") as error:
        config.get_redis_url()
    assert "secret" not in str(error.value)


def test_redis_dotenv_and_process_precedence(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "__file__", str(tmp_path / "app" / "config.py"))
    (tmp_path / ".env").write_text("REDIS_URL=redis://from-file:6379/0\n")
    monkeypatch.setenv("REDIS_URL", "redis://from-process:6379/1")
    assert config.get_redis_url() == "redis://from-process:6379/1"
    monkeypatch.delenv("REDIS_URL")
    assert config.get_redis_url() == "redis://from-file:6379/0"


def test_prefork_worker_resets_pool(monkeypatch):
    from app.database import engine
    from unittest.mock import Mock

    dispose = Mock()
    monkeypatch.setattr(engine, "dispose", dispose)
    reset_database_pool()
    dispose.assert_called_once_with(close=False)
