import asyncio
import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx

from alert import TelegramDispatcher


class MemoryDatabase:
    def __init__(self):
        self.signals = {}

    def pending_alerts(self, limit=100):
        return [s for s in self.signals.values() if s["alert_status"] == "pending"][:limit]

    def set_alert_status(self, identifier, status):
        self.signals[identifier]["alert_status"] = status


def settings(**kwargs):
    values = dict(telegram_token="123:test-secret", telegram_chat_id="-100123",
                  telegram_proxy=None, telegram_queue_size=1, telegram_retry_attempts=3,
                  timeout_seconds=2)
    values.update(kwargs)
    return SimpleNamespace(**values)


def signal(identifier=1):
    return dict(id=identifier, inscode="123", symbol="نمونه", wave=1,
                timestamp=datetime.now(timezone.utc), trigger_price=10000.,
                smart_score=90., buyer_power=3., per_capita_buy=60e6,
                volume_ratio=2., net_real_inflow=5e9, reason="valid", alert_status="pending")


def test_telegram_success_and_token_redaction(caplog):
    requests = []
    async def run():
        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"ok": True})
        db = MemoryDatabase()
        db.signals[1] = signal()
        dispatcher = TelegramDispatcher(settings(), db, transport=httpx.MockTransport(handler))
        with caplog.at_level(logging.INFO, logger="httpx"):
            await dispatcher.start()
            await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        await dispatcher.close()
        assert db.signals[1]["alert_status"] == "sent"
    asyncio.run(run())
    assert requests[0].url.host == "api.telegram.org"
    assert "test-secret" not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_rate_limit_retry_and_permanent_error(monkeypatch):
    calls, delays = [], []
    async def no_wait(delay):
        delays.append(delay)
    monkeypatch.setattr("alert.asyncio.sleep", no_wait)
    async def run():
        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 2}})
            return httpx.Response(401, json={"ok": False})
        dispatcher = TelegramDispatcher(settings(), MemoryDatabase(), transport=httpx.MockTransport(handler))
        assert await dispatcher.send_alert(signal()) is False
        await dispatcher.close()
    asyncio.run(run())
    assert len(calls) == 2 and delays == [2.0]


def test_queue_overflow_remains_durable_and_disabled_is_explicit():
    async def run():
        db = MemoryDatabase()
        db.signals = {i: signal(i) for i in (1, 2)}
        dispatcher = TelegramDispatcher(settings(), db, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"ok": True})))
        assert dispatcher.enqueue(db.signals[1])
        assert dispatcher.enqueue(db.signals[2]) is False
        assert db.signals[2]["alert_status"] == "pending"
        await dispatcher.start()
        await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        dispatcher._refill()
        await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        assert all(s["alert_status"] == "sent" for s in db.signals.values())
        await dispatcher.close()
        db.signals[3] = signal(3)
        disabled = TelegramDispatcher(settings(telegram_token=""), db)
        assert disabled.enqueue(db.signals[3]) is False
        assert db.signals[3]["alert_status"] == "disabled"
        await disabled.close()
    asyncio.run(run())


def test_transient_network_error_retries(monkeypatch):
    calls = []
    async def no_wait(_delay):
        return None
    monkeypatch.setattr("alert.asyncio.sleep", no_wait)
    async def run():
        def handler(request):
            calls.append(request)
            raise httpx.ConnectError("unreachable", request=request)
        dispatcher = TelegramDispatcher(settings(telegram_retry_attempts=2), MemoryDatabase(),
                                        transport=httpx.MockTransport(handler))
        assert await dispatcher.send_alert(signal()) is False
        await dispatcher.close()
    asyncio.run(run())
    assert len(calls) == 2


def test_long_retry_after_does_not_retry_early():
    calls = []
    async def run():
        def handler(request):
            calls.append(request)
            return httpx.Response(429, headers={"Retry-After": "1200"}, json={"ok": False})
        dispatcher = TelegramDispatcher(settings(), MemoryDatabase(), transport=httpx.MockTransport(handler))
        assert await dispatcher.send_alert(signal()) is False
        await dispatcher.close()
    asyncio.run(run())
    assert len(calls) == 1


def test_telegram_proxy_is_explicit_and_environment_is_ignored(monkeypatch):
    captured = {}
    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)
        async def aclose(self):
            pass
    monkeypatch.setattr("alert.httpx.AsyncClient", FakeClient)
    async def run():
        dispatcher = TelegramDispatcher(settings(telegram_proxy="socks5://127.0.0.1:1080"), MemoryDatabase())
        await dispatcher.close()
    asyncio.run(run())
    assert captured["proxy"] == "socks5://127.0.0.1:1080"
    assert captured["trust_env"] is False
