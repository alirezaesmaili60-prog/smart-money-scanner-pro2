"""Optional asynchronous Telegram delivery, isolated from direct market traffic."""
from __future__ import annotations

import asyncio
import logging
import json
import math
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


def _entry_summary(payload: dict) -> str:
    """Show independent frozen entry assessment, never substitute it for money score."""
    try:
        raw=payload.get("entry_quality_json")
        if raw is None and isinstance(payload.get("evidence_json"),str):
            raw=json.loads(payload["evidence_json"]).get("entry_quality_json")
        context=json.loads(raw) if isinstance(raw,str) else {}
        if not isinstance(context,dict):context={}
        value=context.get("entry_score")
        score=f"{value:.1f}/100" if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else "unavailable"
        budget=context.get("reference_order_tomans")
        budget_text=f"{budget:,.0f}" if isinstance(budget,(int,float)) and not isinstance(budget,bool) and math.isfinite(budget) else "unavailable"
        return f"Entry quality (separate): {context.get('status','not_assessed')} | {score} | reference order {budget_text} tomans\n"
    except (TypeError,ValueError,AttributeError):
        return "Entry quality (separate): unavailable\n"


def _accumulation_summary(payload: dict) -> str:
    try:
        raw=payload.get("accumulation_json")
        if raw is None and isinstance(payload.get("evidence_json"),str):
            raw=json.loads(payload["evidence_json"]).get("accumulation_json")
        context=json.loads(raw) if isinstance(raw,str) else {}
        if not isinstance(context,dict):context={}
        return f"Accumulation/breakout (separate): {context.get('state','not_assessed')} | {context.get('confirmation','none')}\n"
    except (TypeError,ValueError,AttributeError):return "Accumulation/breakout (separate): unavailable\n"


def _event_message(event: dict) -> str:
    """Frozen upgrade evidence, never a replacement initial buy candidate."""
    at = event.get("timestamp")
    try:
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        at_text = at.astimezone(ZoneInfo("Asia/Tehran")).isoformat() if at.tzinfo is not None else "unavailable"
    except (AttributeError, TypeError, ValueError):
        at_text = "unavailable"
    price = event.get("current_price", event.get("trigger_price"))
    price_text = f"{price:,.0f}" if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) else "unavailable"
    return ("TSE level-1 confirmation upgrade / ارتقای تأیید سطح ۱\n"
            f"{event.get('symbol', 'unknown')} | {event.get('inscode', 'unknown')}\n"
            f"Original signal ID: {event.get('signal_id', 'unknown')}\n"
            f"Time (Tehran): {at_text}\n"
            f"State: {event.get('previous_state') or 'initial'} -> {event.get('state', 'confirmed')}\n"
            f"Observed price (rials): {price_text}\n"
            f"Level-1 confirmation: {event.get('level_one_confirmation') or 'confirmed'}\n"
            f"Reason: {event.get('reason') or 'confirmation upgraded'}\n"
            +_entry_summary(event)+_accumulation_summary(event)+
            "This updates a previous candidate; it is not a new buy order. No order was submitted.")


def _message(signal: dict) -> str:
    if signal.get('_kind')=='opportunity_event':
        from opportunity_view import alert_message
        return alert_message(signal)
    if signal.get("_kind") == "signal_event" or ("event_type" in signal and "state" in signal):
        return _event_message(signal)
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
            f"Reason: {signal['reason']}\n"+_entry_summary(signal)+_accumulation_summary(signal)+"No order was submitted.")


class TelegramDispatcher:
    def __init__(self, settings, database, *, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.database = database
        self.enabled = bool(settings.telegram_token and settings.telegram_chat_id)
        self.queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=settings.telegram_queue_size)
        self._queued: set[int | tuple[str, int]] = set()
        self._prefer_events = False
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
            pending_events = getattr(self.database, "pending_signal_events", None)
            if callable(pending_events):
                while pending := pending_events(limit=100):
                    for event in pending:
                        self.database.set_event_alert_status(event["id"], "disabled")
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

    def enqueue_event(self, event: dict) -> bool:
        """Queue a durable upgrade notification without blocking market polling."""
        if not self.enabled:
            setter = getattr(self.database, "set_event_alert_status", None)
            if callable(setter):
                setter(event["id"], "disabled")
            return False
        key = ("signal_event", event["id"])
        if key in self._queued:
            return True
        item = dict(event, _kind="signal_event")
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            return False
        self._queued.add(key)
        return True

    @staticmethod
    def _queue_key(item):
        return ("signal_event", item["id"]) if item.get("_kind") == "signal_event" else item["id"]

    def _mark_delivery(self, item, status):
        if item.get("_kind") == "signal_event":
            self.database.set_event_alert_status(item["id"], status)
        else:
            self.database.set_alert_status(item["id"], status)

    def _alert_is_current(self, item):
        checker = getattr(self.database, "alert_is_current", None)
        if not callable(checker):
            # Compatibility with injected legacy repositories; real Database
            # requires fresh persisted lifecycle evidence before delivery.
            return True
        if item.get("_kind") == "signal_event" or ("event_type" in item and "state" in item):
            return bool(checker(item["signal_id"], event_id=item["id"]))
        return bool(checker(item["id"]))

    def _refill(self) -> None:
        # Alternate first choice across refills so neither durable outbox starves.
        signals = iter(self.database.pending_alerts(limit=self.settings.telegram_queue_size))
        pending_events = getattr(self.database, "pending_signal_events", None)
        events = iter(pending_events(limit=self.settings.telegram_queue_size) if callable(pending_events) else ())
        sources = [(events, self.enqueue_event), (signals, self.enqueue)] if self._prefer_events else [(signals, self.enqueue), (events, self.enqueue_event)]
        self._prefer_events = not self._prefer_events
        while sources and not self.queue.full():
            remaining = []
            for source, enqueue in sources:
                try:
                    item = next(source)
                except StopIteration:
                    continue
                enqueue(item)
                remaining.append((source, enqueue))
                if self.queue.full():
                    break
            sources = remaining

    async def send_alert(self, signal: dict) -> bool:
        """Finite retries; never log exceptions whose URL could expose the token."""
        if not self.enabled:
            return False
        url = f"https://api.telegram.org/bot{self.settings.telegram_token}/sendMessage"
        for attempt in range(self.settings.telegram_retry_attempts):
            # A retry may follow a rate-limit delay during which the market
            # evidence weakened, expired or was superseded by a newer event.
            if not self._alert_is_current(signal):
                return False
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
                if not self._alert_is_current(signal):
                    self._mark_delivery(signal, "disabled")
                    log.info("Telegram alert disabled because current evidence is unavailable or stale")
                    continue
                sent = await self.send_alert(signal)
                if not sent and not self._alert_is_current(signal):
                    self._mark_delivery(signal, "disabled")
                    log.info("Telegram alert disabled because current evidence is unavailable or stale")
                    continue
                self._mark_delivery(signal, "sent" if sent else "failed")
                if not sent:
                    log.warning("Telegram alert %s could not be delivered", signal["id"])
            except asyncio.CancelledError:
                # Leave pending for restart; delivery may have occurred before cancellation.
                raise
            except Exception:
                # Do not include arbitrary request exception details containing credentials.
                log.error("Telegram delivery worker failed for alert %s; remains pending", signal["id"])
            finally:
                self._queued.discard(self._queue_key(signal))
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
