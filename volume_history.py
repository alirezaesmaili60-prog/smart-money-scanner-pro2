"""Local-only background official daily context; live polling never waits for history."""
import asyncio
from dataclasses import replace
from datetime import timedelta
import json
import logging
from pathlib import Path
import time

from config import TEHRAN
from history import HistoryClient, HistoryCooldown, HistoryStore, parse_clients, parse_prices
from history_features import daily_features, with_live_ratios
from accumulation import build_accumulation_history

log = logging.getLogger(__name__)


def _baseline_from_context(context):
    sessions = min(30, context['price_sessions'])
    status = 'ready' if sessions == 30 else 'insufficient'
    if context['price_status'] == 'stale':
        status = 'stale'
    if status == 'ready' and context['window_status']['volume_30'] != 'ready':
        status = context['window_status']['volume_30']
    average = context['average_volume_30d'] if status == 'ready' else None
    if status == 'ready' and average is None:
        status = 'invalid'
    return dict(average_volume_30d=average, history_sessions=sessions,
                history_last_session=context['last_session'], history_status=status)


def baseline(payload, inscode, day):
    """Backward-compatible 30-session baseline with reference-break protection."""
    return _baseline_from_context(daily_features(payload, None, inscode, day))


class VolumeHistory:
    def __init__(self, settings, *, client=None, sleep=None):
        self.settings = settings
        self.client = client or HistoryClient(settings)
        self.sleep = sleep or asyncio.sleep
        self.folder = Path(settings.database_path).parent/'data'/'volume_history'
        self.cache = {}
        self.documents = {}
        self.complete = set()
        self.pending = set()
        self.retry_at = {}
        self.queue = asyncio.Queue(maxsize=1000)
        self.task = None
        self.cooldown_until = 0.
        self.next_request_at = 0.
        self.history_store = None
        self.exported = set()

    def start(self):
        if self.task is None:
            self.task = asyncio.create_task(self._worker())

    def _path(self, code, day):
        if not code.isdigit():
            raise ValueError('Invalid inscode')
        return self.folder/day.isoformat()/(code+'.json')

    def _cache_document(self, key, document):
        code, day = key
        if document['inscode'] != code or document['asof'] != day.isoformat():
            raise ValueError('Cache identity')
        client_payload = document.get('clients_payload')
        context = daily_features(document['payload'], client_payload, code, day)
        values = _baseline_from_context(context)
        values['daily_context'] = context
        values['accumulation_context']=build_accumulation_history(document['payload'],client_payload,code,day,self.settings)
        self.cache[key] = values
        self.documents[key] = document
        if client_payload is not None and context['client_status'] == 'ready':
            self.complete.add(key)
        else:
            self.complete.discard(key)

    def _export_history(self,key,document):
        """Reuse completed daily inputs for local evaluation; never another request."""
        code,day=key
        token=(code,day,document.get('clients_payload') is not None)
        if token in self.exported:return
        try:
            prices=parse_prices(document['payload'],code,start=day-timedelta(days=365),end=day-timedelta(days=1))
            clients=(parse_clients(document['clients_payload'],code,start=day-timedelta(days=365),end=day-timedelta(days=1))
                     if document.get('clients_payload') is not None else [])
            if not prices:return
            if self.history_store is None:
                path=getattr(self.settings,'evaluation_history_path',None) or Path(self.settings.database_path).parent/'data'/'history.sqlite3'
                self.history_store=HistoryStore(path)
            self.history_store.save(prices,clients,source='tsetmc_daily_api')
            self.exported.add(token)
        except Exception as exc:
            # Outcome persistence cannot discard valid live context or disclose URLs.
            log.warning('Local evaluation history unavailable (%s)',type(exc).__name__)

    def _save_document(self, key, document):
        path = self._path(*key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(document, allow_nan=False), encoding='utf-8')
        temp.replace(path)
        self._cache_document(key, document)
        self._export_history(key,document)

    def apply(self, snapshot):
        day = snapshot.timestamp.astimezone(TEHRAN).date()
        stocks = []
        ranked = sorted(snapshot.stocks, key=lambda s: (s.real_buy_volume-s.real_sell_volume)*s.last_price, reverse=True)
        scheduled = 0
        for stock in ranked:
            key = (stock.inscode, day)
            if key not in self.cache:
                try:
                    document = json.loads(self._path(*key).read_text(encoding='utf-8'))
                    self._cache_document(key, document)
                    self._export_history(key,document)
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            if (key not in self.complete and key not in self.pending and scheduled < self.settings.volume_history_max_per_cycle
                    and time.monotonic() >= self.retry_at.get(key, 0) and not self.queue.full()):
                self.queue.put_nowait(key)
                self.pending.add(key)
                scheduled += 1
            values = dict(self.cache.get(key, dict(history_status='pending' if key in self.pending else 'unavailable')))
            context = values.get('daily_context')
            if context:
                values['daily_context'] = with_live_ratios(context, stock)
            stocks.append(replace(stock, **values))
        return replace(snapshot, stocks=stocks)

    async def _get(self, route):
        delay = max(0., max(self.cooldown_until, self.next_request_at)-time.monotonic())
        if delay:
            await self.sleep(delay)
        try:
            return await self.client.get(route)
        finally:
            self.next_request_at = time.monotonic()+self.settings.volume_history_interval_seconds

    def _failed(self, key, exc):
        delay = max(600., exc.seconds if isinstance(exc, HistoryCooldown) else 0.)
        self.retry_at[key] = time.monotonic()+delay
        if isinstance(exc, HistoryCooldown):
            self.cooldown_until = time.monotonic()+delay
        log.warning('Daily history unavailable for %s (%s)', key[0], type(exc).__name__)

    async def _worker(self):
        while True:
            key = await self.queue.get()
            code, day = key
            try:
                document = self.documents.get(key)
                if document is None:
                    payload = await self._get(f'ClosingPrice/GetClosingPriceDailyList/{code}/0')
                    # Persist prices before clients so client failure does not discard valid volume history.
                    baseline(payload, code, day)
                    document = dict(schema_version=2, inscode=code, asof=day.isoformat(), payload=payload)
                    self._save_document(key, document)
                client_payload = await self._get(f'ClientType/GetClientTypeHistory/{code}')
                # Reject malformed schema, but incomplete valid histories remain explicitly partial.
                parse_clients(client_payload, code, start=day-timedelta(days=365), end=day-timedelta(days=1))
                document = dict(document, schema_version=2, clients_payload=client_payload)
                self._save_document(key, document)
                self.retry_at.pop(key, None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._failed(key, exc)
            finally:
                self.pending.discard(key)
                self.queue.task_done()

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        await self.client.close()
        if self.history_store is not None:
            self.history_store.close()
