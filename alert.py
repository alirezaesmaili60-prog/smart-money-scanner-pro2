"""Optional asynchronous Telegram delivery, isolated from direct market traffic."""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)


class _TokenRedactor(logging.Filter):
    def __init__(self, token: str):
        super().__init__()
        self.token = token

    def filter(self, record: logging.LogRecord) -> bool:
        if self.token:
            record.msg = record.getMessage().replace(self.token, "[REDACTED]")
            record.args = ()
        return True


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        value = response.headers.get("Retry-After")
        if value:
            try:
                return max(0.0, float(value))
            except ValueError:
                try:
                    deadline = parsedate_to_datetime(value)
                    return max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds())
                except (TypeError, ValueError):
                    pass
        try:
            seconds = response.json().get("parameters", {}).get("retry_after")
            if seconds is not None:
                return max(0.0, float(seconds))
        except (ValueError, TypeError, AttributeError):
            pass
    return min(30.0, 2 ** attempt + random.uniform(0, 0.5))


def _message(signal: dict) -> str:
    return ("TSE rule-based candidate / نامزد ورود پول حقیقی\n"
            f"{signal['symbol']} | {signal['inscode']} | wave {signal['wave']}\n"
            f"Time (Tehran): {signal['timestamp'].astimezone(ZoneInfo('Asia/Tehran')).isoformat()}\n"
            f"Price (rials): {signal['trigger_price']:,.0f}\n"
            f"Score: {signal['smart_score']:.1f}/100\n"
            f"Buyer power: {signal['buyer_power']:.2f}\n"
            f"Per-capita buy (tomans): {signal['per_capita_buy']:,.0f}\n"
            f"Volume/base: {signal['volume_ratio']:.2f}\n"
            f"Estimated inflow (tomans): {signal['net_real_inflow']:,.0f}\n"
            f"Volume/30 sessions: {signal.get('volume_ratio_30d') or 'unavailable'}\n"
            f"Supplementary: {signal.get('signal_confirmation') or 'unavailable'}\n"
            f"Transfer warning (heuristic): {signal.get('transfer_risk') or 'unknown'}\n"
            f"Transfer reasons: {signal.get('transfer_reason') or 'not assessed'}\n"
            f"Level-1 confirmation: {signal.get('level_one_confirmation') or 'unavailable'}\n"
            f"Level-1 reasons: {signal.get('level_one_reasons') or 'not assessed'}\n"
            f"Reason: {signal['reason']}\nNo order was submitted.")


class TelegramDispatcher:
    def __init__(self, settings, database, *, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.database = database
        self.enabled = bool(settings.telegram_token and settings.telegram_chat_id)
        self.queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=settings.telegram_queue_size)
        self._queued: set[int] = set()
        self._worker_task: asyncio.Task | None = None
        self._closing = False
        self._redactor = _TokenRedactor(settings.telegram_token or "")
        logging.getLogger("httpx").addFilter(self._redactor)
        self.client = httpx.AsyncClient(
            timeout=settings.timeout_seconds, trust_env=False,
            proxy=settings.telegram_proxy or None, transport=transport,
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
        )

    async def start(self) -> None:
        if self._worker_task is not None:
            return
        self._closing = False
        if not self.enabled:
            # Mark every existing pending item explicitly, not just one queue batch.
            while pending := self.database.pending_alerts(limit=100):
                for signal in pending:
                    self.database.set_alert_status(signal["id"], "disabled")
            return
        self._refill()
        if self.enabled:
            self._worker_task = asyncio.create_task(self._worker(), name="telegram-alerts")

    def enqueue(self, signal: dict) -> bool:
        """Never block the polling loop. Overflow stays durable and pending."""
        if not self.enabled:
            self.database.set_alert_status(signal["id"], "disabled")
            return False
        if signal["id"] in self._queued:
            return True
        try:
            self.queue.put_nowait(signal)
        except asyncio.QueueFull:
            return False
        self._queued.add(signal["id"])
        return True

    def _refill(self) -> None:
        for signal in self.database.pending_alerts(limit=self.settings.telegram_queue_size):
            self.enqueue(signal)

    async def send_alert(self, signal: dict) -> bool:
        """Finite retries; never log exceptions whose URL could expose the token."""
        if not self.enabled:
            return False
        url = f"https://api.telegram.org/bot{self.settings.telegram_token}/sendMessage"
        for attempt in range(self.settings.telegram_retry_attempts):
            response = None
            try:
                response = await self.client.post(url, json={
                    "chat_id": self.settings.telegram_chat_id,
                    "text": _message(signal),
                    "disable_web_page_preview": True,
                })
                if response.is_success:
                    payload = response.json()
                    return isinstance(payload, dict) and payload.get("ok") is True
                if response.status_code != 429 and response.status_code < 500:
                    return False
            except (httpx.HTTPError, ValueError):
                pass
            if attempt + 1 < self.settings.telegram_retry_attempts:
                delay = _retry_delay(response, attempt)
                if delay > 60:
                    # Do not retry earlier than a long server-mandated cooldown.
                    # Persist failure for manual review rather than blocking the worker.
                    return False
                await asyncio.sleep(delay)
        return False

    async def _worker(self) -> None:
        while True:
            try:
                signal = await asyncio.wait_for(self.queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                if self._closing:
                    return
                self._refill()
                continue
            try:
                sent = await self.send_alert(signal)
                self.database.set_alert_status(signal["id"], "sent" if sent else "failed")
                if not sent:
                    log.warning("Telegram alert %s could not be delivered", signal["id"])
            except asyncio.CancelledError:
                # Leave pending for restart; delivery may have occurred before cancellation.
                raise
            except Exception:
                # Do not include arbitrary request exception details containing credentials.
                log.error("Telegram delivery worker failed for alert %s; remains pending", signal["id"])
            finally:
                self._queued.discard(signal["id"])
                self.queue.task_done()

    async def close(self) -> None:
        self._closing = True
        if self._worker_task:
            try:
                await asyncio.wait_for(self.queue.join(), timeout=10)
            except asyncio.TimeoutError:
                pass
            self._worker_task.cancel()
            await asyncio.gather(self._worker_task, return_exceptions=True)
            self._worker_task = None
        await self.client.aclose()
        logging.getLogger("httpx").removeFilter(self._redactor)
