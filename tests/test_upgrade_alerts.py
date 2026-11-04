"""Upgrade outbox notifications use mocked Telegram only."""
import asyncio
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import httpx

from alert import TelegramDispatcher, _message


class MemoryDatabase:
    def __init__(self):
        self.signals = {}
        self.events = {}

    def pending_alerts(self, limit=100):
        return [s for s in self.signals.values() if s['alert_status'] == 'pending'][:limit]

    def set_alert_status(self, identifier, status):
        self.signals[identifier]['alert_status'] = status

    def pending_signal_events(self, limit=100):
        return [s for s in self.events.values() if s['alert_status'] == 'pending'][:limit]

    def set_event_alert_status(self, identifier, status):
        self.events[identifier]['alert_status'] = status


def settings(**kwargs):
    values = dict(telegram_token='123:test-secret', telegram_chat_id='-100123',
                  telegram_proxy=None, telegram_queue_size=2, telegram_retry_attempts=1,
                  timeout_seconds=2)
    values.update(kwargs)
    return SimpleNamespace(**values)


def original(identifier=1):
    return dict(id=identifier, inscode='123', symbol='نمونه', wave=1,
                timestamp=datetime.now(timezone.utc), trigger_price=10000.,
                smart_score=90., buyer_power=3., per_capita_buy=60e6,
                volume_ratio=2., net_real_inflow=5e9, reason='valid', alert_status='pending')


def upgrade(identifier=1):
    return dict(id=identifier, signal_id=1, inscode='123', symbol='نمونه',
                timestamp=datetime.now(timezone.utc), previous_state='initial', state='confirmed',
                current_price=10100., level_one_confirmation='confirmed',
                event_type='upgrade', reason='observed_confirmation', alert_status='pending')


def test_upgrade_and_original_same_identifier_are_distinct_and_frozen():
    async def scenario():
        requests = []
        def handler(request):
            requests.append(json.loads(request.content)['text'])
            return httpx.Response(200, json={'ok': True})
        db = MemoryDatabase()
        db.signals[1] = original()
        db.events[1] = upgrade()
        dispatcher = TelegramDispatcher(settings(), db, transport=httpx.MockTransport(handler))
        assert dispatcher.enqueue(db.signals[1])
        assert dispatcher.enqueue_event(db.events[1])
        assert dispatcher._queued == {1, ('signal_event', 1)}
        assert '_kind' not in db.events[1]
        # Queued notification keeps the event value at insertion, not a mutable dict.
        db.events[1]['current_price'] = 99999
        await dispatcher.start()
        await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        await dispatcher.close()
        assert db.signals[1]['alert_status'] == 'sent'
        assert db.events[1]['alert_status'] == 'sent'
        assert not dispatcher._queued
        assert len(requests) == 2
        assert 'نامزد ورود پول حقیقی' in requests[0]
        assert 'ارتقای تأیید سطح ۱' in requests[1]
        assert '10,100' in requests[1] and '99,999' not in requests[1]
        assert 'not a new buy order' in requests[1]
    asyncio.run(scenario())


def test_upgrade_overflow_remains_durable_then_recovers_after_restart():
    async def scenario():
        db = MemoryDatabase()
        db.signals[1] = original()
        db.events[1] = upgrade()
        first = TelegramDispatcher(settings(telegram_queue_size=1), db, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={'ok': True})))
        assert first.enqueue(db.signals[1])
        assert first.enqueue_event(db.events[1]) is False
        assert db.events[1]['alert_status'] == 'pending'
        await first.start()
        await asyncio.wait_for(first.queue.join(), timeout=2)
        await first.close()
        second = TelegramDispatcher(settings(telegram_queue_size=1), db, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={'ok': True})))
        await second.start()
        await asyncio.wait_for(second.queue.join(), timeout=2)
        await second.close()
        assert db.events[1]['alert_status'] == 'sent'
    asyncio.run(scenario())


def test_disabled_start_drains_both_outboxes_beyond_one_batch():
    async def scenario():
        db = MemoryDatabase()
        db.signals = {i: original(i) for i in range(105)}
        db.events = {i: upgrade(i) for i in range(107)}
        dispatcher = TelegramDispatcher(settings(telegram_token='', telegram_chat_id=''), db)
        await dispatcher.start()
        assert all(s['alert_status'] == 'disabled' for s in db.signals.values())
        assert all(s['alert_status'] == 'disabled' for s in db.events.values())
        db.events[999] = upgrade(999)
        assert dispatcher.enqueue_event(db.events[999]) is False
        assert db.events[999]['alert_status'] == 'disabled'
        await dispatcher.close()
    asyncio.run(scenario())


def test_refill_alternates_single_slot_between_outboxes():
    async def scenario():
        db = MemoryDatabase()
        db.signals = {i: original(i) for i in range(4)}
        db.events = {i: upgrade(i) for i in range(4)}
        dispatcher = TelegramDispatcher(settings(telegram_queue_size=1), db)
        dispatcher._refill()
        item = dispatcher.queue.get_nowait()
        assert item.get('_kind') is None
        db.set_alert_status(item['id'], 'sent')
        dispatcher._queued.discard(dispatcher._queue_key(item))
        dispatcher.queue.task_done()
        dispatcher._refill()
        item = dispatcher.queue.get_nowait()
        assert item['_kind'] == 'signal_event'
        dispatcher._queued.discard(dispatcher._queue_key(item))
        dispatcher.queue.task_done()
        await dispatcher.close()
    asyncio.run(scenario())


def test_upgrade_permanent_failure_marks_event_only():
    async def scenario():
        db = MemoryDatabase()
        db.signals[1] = original()
        db.signals[1]['alert_status'] = 'disabled'
        db.events[1] = upgrade()
        dispatcher = TelegramDispatcher(settings(), db, transport=httpx.MockTransport(
            lambda request: httpx.Response(401, json={'ok': False})))
        await dispatcher.start()
        await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        await dispatcher.close()
        assert db.events[1]['alert_status'] == 'failed'
        assert db.signals[1]['alert_status'] == 'disabled'
    asyncio.run(scenario())


def test_upgrade_message_accepts_partial_frozen_event_without_original_metrics():
    event = upgrade()
    event.pop('current_price')
    event['timestamp'] = event['timestamp'].isoformat()
    text = _message(event)
    assert 'unavailable' in text
    assert 'initial -> confirmed' in text
    assert 'Original signal ID: 1' in text
    assert 'Score:' not in text


class LifecycleMemoryDatabase(MemoryDatabase):
    def __init__(self):
        super().__init__()
        self.state = 'confirmed'
        self.current_event_id = 1
        self.checks = []

    def alert_is_current(self, signal_id, *, event_id=None, now=None):
        self.checks.append((signal_id, event_id))
        return (self.state in {'initial', 'confirmed'} if event_id is None else
                self.state == 'confirmed' and event_id == self.current_event_id)


def test_queued_original_and_upgrade_are_disabled_when_state_expires_before_send():
    async def scenario():
        requests = []
        db = LifecycleMemoryDatabase()
        db.signals[1] = original()
        db.events[1] = upgrade()
        dispatcher = TelegramDispatcher(settings(), db, transport=httpx.MockTransport(
            lambda request: requests.append(request) or httpx.Response(200, json={'ok': True})))
        assert dispatcher.enqueue(db.signals[1])
        assert dispatcher.enqueue_event(db.events[1])
        db.state = 'expired'
        await dispatcher.start()
        await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        await dispatcher.close()
        assert requests == []
        assert db.signals[1]['alert_status'] == 'disabled'
        assert db.events[1]['alert_status'] == 'disabled'
        assert (1, None) in db.checks and (1, 1) in db.checks
    asyncio.run(scenario())


def test_upgrade_rechecks_current_event_before_retry_and_disables_when_superseded(monkeypatch):
    async def no_wait(delay):
        pass
    monkeypatch.setattr('alert.asyncio.sleep', no_wait)
    async def scenario():
        requests = []
        db = LifecycleMemoryDatabase()
        db.events[1] = upgrade()
        def handler(request):
            requests.append(request)
            db.current_event_id = 2
            return httpx.Response(429, json={'ok': False, 'parameters': {'retry_after': 1}})
        dispatcher = TelegramDispatcher(settings(telegram_retry_attempts=3), db,
                                         transport=httpx.MockTransport(handler))
        await dispatcher.start()
        await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        await dispatcher.close()
        assert len(requests) == 1
        assert db.events[1]['alert_status'] == 'disabled'
        assert all(event_id == 1 for _, event_id in db.checks)
    asyncio.run(scenario())


def test_current_upgrade_still_delivers_and_records_event_status():
    async def scenario():
        db = LifecycleMemoryDatabase()
        db.events[1] = upgrade()
        requests = []
        dispatcher = TelegramDispatcher(settings(), db, transport=httpx.MockTransport(
            lambda request: requests.append(request) or httpx.Response(200, json={'ok': True})))
        await dispatcher.start()
        await asyncio.wait_for(dispatcher.queue.join(), timeout=2)
        await dispatcher.close()
        assert len(requests) == 1 and db.events[1]['alert_status'] == 'sent'
    asyncio.run(scenario())
