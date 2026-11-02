from dataclasses import replace
from datetime import datetime, timezone
import pytest
from config import Settings


def test_settings_env_types_secrets_and_fractional_interval(monkeypatch):
    monkeypatch.setenv("TSE_POLL_INTERVAL_SECONDS", "0.5")
    monkeypatch.setenv("TSE_SCORE_WEIGHTS", "20,20,20,20,20")
    monkeypatch.setenv("TSE_STRICT_QUEUE", "false")
    monkeypatch.setenv("TSE_TELEGRAM_TOKEN", "secret-test-value")
    monkeypatch.setenv("TSE_TELEGRAM_CHAT_ID", "chat-test-value")
    settings = Settings.from_env()
    assert settings.poll_interval_seconds == 0.5
    assert settings.score_weights == (20,) * 5
    assert settings.strict_queue is False
    assert "secret-test-value" not in repr(settings)
    assert "chat-test-value" not in repr(settings)


@pytest.mark.parametrize("changes", [
    {"market_url": "http://old.tsetmc.com/example"},
    {"market_url": "https://tsetmc.com.attacker.test/example"},
    {"score_weights": (1, 2, 3, 4, 5)},
    {"poll_interval_seconds": float("nan")},
    {"telegram_token": "unpaired"},
    {"market_open": "13:00"},
    {"retry_attempts": 1.5},
    {"enrichment_concurrency": True},
    {"enrichment_cache_seconds": 60},
])
def test_invalid_config_fails_clearly(changes):
    with pytest.raises(ValueError):
        replace(Settings(), **changes)


def test_tehran_session_not_host_timezone():
    settings = Settings()
    assert settings.in_trading_session(datetime(2026, 11, 2, 6, 0, tzinfo=timezone.utc))
    assert not settings.in_trading_session(datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc))
    assert not settings.in_trading_session(datetime(2026, 10, 30, 6, 0, tzinfo=timezone.utc))
