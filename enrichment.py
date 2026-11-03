"""Optional direct official instrument metadata for promising live candidates.

The response contract is covered by synthetic tests, not a live verification.
Unknown fields never imply an equity or permission to trade. State timestamps
describe the last state change, while receipt time bounds our status cache.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
import logging
import math
import random
import unicodedata
from zoneinfo import ZoneInfo

import httpx

from domain import MarketSnapshot, StockSnapshot

TEHRAN = ZoneInfo("Asia/Tehran")
LOGGER = logging.getLogger(__name__)
ENDPOINT = "https://cdn.tsetmc.com/api/Instrument/GetInstrumentInfo/{}"


class EnrichmentError(ValueError):
    """Unsupported or inconsistent metadata; no tradability is inferred."""


@dataclass(frozen=True)
class InstrumentMetadata:
    instrument_type: str
    trading_status: str
    state_changed_at: datetime
    sector_name: str | None = None


@dataclass(frozen=True)
class _CacheEntry:
    metadata: InstrumentMetadata
    received_at: datetime
    classification_day: date
    normalized_symbol: str


def _symbol(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).replace("ي", "ی").replace("ك", "ک").replace("\u200c", "").split())


def parse_instrument_info(payload: dict, stock: StockSnapshot, now: datetime,
                          future_tolerance_seconds: float = 15) -> InstrumentMetadata:
    """Strict supported JSON contract; no inference from company-name fields."""
    if not isinstance(payload, dict) or not isinstance(payload.get("instrumentInfo"), dict):
        raise EnrichmentError("Missing instrumentInfo object")
    info = payload["instrumentInfo"]
    raw_code = info.get("insCode")
    if isinstance(raw_code, bool) or not isinstance(raw_code, (str, int)) or str(raw_code) != stock.inscode:
        raise EnrichmentError("Instrument code mismatch")
    raw_symbol = info.get("lVal18AFC")
    if not isinstance(raw_symbol, str) or not _symbol(raw_symbol) or _symbol(raw_symbol) != _symbol(stock.symbol):
        raise EnrichmentError("Instrument symbol mismatch")
    yval = info.get("yVal")
    if isinstance(yval, bool) or not isinstance(yval, (int, str)) or not str(yval).isdigit():
        raise EnrichmentError("Missing numeric instrument classification")
    state = info.get("instrumentState")
    if not isinstance(state, dict):
        raise EnrichmentError("Missing instrument state")
    state_code = state.get("cEtaval")
    if not isinstance(state_code, str) or not state_code.strip():
        raise EnrichmentError("Missing instrument state code")
    try:
        raw_date, raw_time = state["dEven"], state["hEven"]
        if isinstance(raw_date, bool) or isinstance(raw_time, bool):
            raise ValueError
        digits = str(raw_date)
        clock = str(raw_time).zfill(6)
        if len(digits) != 8 or len(clock) != 6 or not digits.isdigit() or not clock.isdigit():
            raise ValueError
        changed_at = datetime.combine(
            date(int(digits[:4]), int(digits[4:6]), int(digits[6:])),
            time(int(clock[:2]), int(clock[2:4]), int(clock[4:])), TEHRAN,
        ).astimezone(timezone.utc)
    except (KeyError, TypeError, ValueError) as exc:
        raise EnrichmentError("Invalid state-change timestamp") from exc
    if changed_at > now + timedelta(seconds=future_tolerance_seconds):
        raise EnrichmentError("Future state-change timestamp")
    sector = info.get("sector")
    sector_name = sector.get("lSecVal") if isinstance(sector, dict) else None
    if not isinstance(sector_name, str) or not sector_name.strip():
        sector_name = None
    return InstrumentMetadata(
        instrument_type="equity" if int(yval) == 300 else "other",
        trading_status="active" if state_code.strip() == "A" else "halted",
        state_changed_at=changed_at,
        sector_name=sector_name.strip() if sector_name else None,
    )


def _positive(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


class OfficialEnricher:
    """Enrich a bounded, rotating set of likely candidates using direct HTTPS."""

    def __init__(self, settings, *, transport: httpx.AsyncBaseTransport | None = None,
                 clock=None):
        self.settings = settings
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._cache: dict[str, _CacheEntry] = {}
        self._attempted_at: dict[str, datetime] = {}
        self.error_count = 0
        self.last_error_count = 0
        self.last_errors: list[dict] = []
        self._cooldown_until: datetime | None = None
        self._client = httpx.AsyncClient(
            trust_env=False, verify=True, timeout=settings.timeout_seconds,
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                     "Accept": "application/json", "Connection": "keep-alive",
                     "Cache-Control": "no-cache", "Pragma": "no-cache"},
            transport=transport,
        )

    async def close(self):
        await self._client.aclose()

    def _candidate(self, stock: StockSnapshot) -> bool:
        if not all(_positive(value) for value in (stock.last_price, stock.previous_close,
                                                  stock.base_volume, stock.total_volume,
                                                  stock.real_buy_volume, stock.real_buy_count,
                                                  stock.real_sell_volume, stock.real_sell_count)):
            return False
        if max(stock.real_buy_volume, stock.real_sell_volume) > stock.total_volume:
            return False
        power = (stock.real_buy_volume / stock.real_buy_count) / (stock.real_sell_volume / stock.real_sell_count)
        per_capita = stock.real_buy_volume * stock.last_price / stock.real_buy_count / 10
        change = (stock.last_price / stock.previous_close - 1) * 100
        return (power >= self.settings.buyer_power_min
                and per_capita >= self.settings.per_capita_min
                and stock.total_volume / stock.base_volume >= self.settings.volume_ratio_min
                and self.settings.price_change_min <= change <= self.settings.price_change_max
                and stock.real_buy_volume > stock.real_sell_volume)

    async def _request(self, stock: StockSnapshot) -> _CacheEntry:
        if not stock.inscode.isdigit():
            raise EnrichmentError("Invalid instrument code")
        if self._cooldown_until is not None and self._clock() < self._cooldown_until:
            raise EnrichmentError("Official endpoint is in cooldown")
        attempts = max(1, int(self.settings.retry_attempts))
        for attempt in range(attempts):
            response = None
            try:
                response = await self._client.get(ENDPOINT.format(stock.inscode), follow_redirects=False)
                delay = self.settings.backoff_seconds * 2 ** attempt + random.uniform(0, .5)
                if response.status_code in {408, 425, 429, 500, 502, 503, 504}:
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait = float(retry_after)
                            if math.isfinite(wait) and wait >= 0:
                                delay = max(delay, wait)
                        except ValueError:
                            try:
                                wait = (parsedate_to_datetime(retry_after) - self._clock()).total_seconds()
                                delay = max(delay, wait)
                            except (ValueError, TypeError, OverflowError):
                                pass
                    if response.status_code == 429:
                        self._cooldown_until = self._clock() + timedelta(seconds=delay)
                    if delay > 30:
                        self._cooldown_until = self._clock() + timedelta(seconds=delay)
                        raise EnrichmentError("Official endpoint requested cooldown")
                    if attempt + 1 < attempts:
                        await asyncio.sleep(delay)
                        continue
                response.raise_for_status()
                received_at = self._clock()
                age = response.headers.get("Age")
                if age is not None:
                    try:
                        age_value = float(age)
                    except ValueError as exc:
                        raise EnrichmentError("Invalid HTTP cache age") from exc
                    if not math.isfinite(age_value) or age_value < 0 or age_value > min(30, self.settings.enrichment_cache_seconds):
                        raise EnrichmentError("Official metadata response is cached too long")
                metadata = parse_instrument_info(response.json(), stock, received_at,
                                                 self.settings.max_source_skew_seconds)
                return _CacheEntry(metadata, received_at, received_at.astimezone(TEHRAN).date(), _symbol(stock.symbol))
            except httpx.TransportError:
                if attempt + 1 == attempts:
                    raise
                await asyncio.sleep(self.settings.backoff_seconds * 2 ** attempt + random.uniform(0, .5))
        raise EnrichmentError("Official metadata retries exhausted")

    async def enrich(self, snapshot: MarketSnapshot) -> MarketSnapshot:
        self.last_error_count = 0
        self.last_errors = []
        if not self.settings.enrichment_enabled or snapshot.source != "live":
            return snapshot
        now = self._clock()
        local_date = now.astimezone(TEHRAN).date()
        ttl = min(30, self.settings.enrichment_cache_seconds)
        self._cache = {code: entry for code, entry in self._cache.items()
                       if entry.classification_day == local_date}
        candidates = []
        for stock in snapshot.stocks:
            cache = self._cache.get(stock.inscode)
            if cache and cache.normalized_symbol != _symbol(stock.symbol):
                self._cache.pop(stock.inscode, None)
                self._attempted_at.pop(stock.inscode, None)
                cache = None
            if cache and cache.metadata.instrument_type == "other":
                continue
            if cache and 0 <= (now - cache.received_at).total_seconds() < ttl:
                continue
            last_attempt = self._attempted_at.get(stock.inscode)
            if last_attempt and (now - last_attempt).total_seconds() < ttl:
                continue
            if self._candidate(stock):
                candidates.append(stock)
        # Oldest attempts first provides rotation when more than the request
        # budget qualify. Within that tier prioritize the largest inflow.
        candidates.sort(key=lambda stock: (
            self._attempted_at.get(stock.inscode, datetime.min.replace(tzinfo=timezone.utc)),
            -(stock.real_buy_volume - stock.real_sell_volume) * stock.last_price,
        ))
        semaphore = asyncio.Semaphore(self.settings.enrichment_concurrency)

        async def update(stock):
            async with semaphore:
                self._attempted_at[stock.inscode] = self._clock()
                try:
                    self._cache[stock.inscode] = await self._request(stock)
                except (httpx.HTTPError, ValueError, TypeError, OverflowError) as exc:
                    self.error_count += 1
                    self.last_error_count += 1
                    if isinstance(exc, EnrichmentError):
                        reason = str(exc)  # Parser errors contain fixed public descriptions only.
                    elif isinstance(exc, httpx.HTTPStatusError):
                        reason = f"HTTP {exc.response.status_code}"
                    elif isinstance(exc, httpx.TransportError):
                        reason = type(exc).__name__
                    else:
                        reason = "Invalid API JSON/schema"
                    self.last_errors.append({"inscode":stock.inscode,"reason":reason})
                    LOGGER.warning("Official instrument enrichment failed for %s: %s; remains unverified",stock.inscode,reason)

        await asyncio.gather(*(update(stock) for stock in candidates[:self.settings.enrichment_max_per_cycle]))
        now = self._clock()
        stocks = []
        for stock in snapshot.stocks:
            cache = self._cache.get(stock.inscode)
            if cache is None or cache.classification_day != now.astimezone(TEHRAN).date():
                stocks.append(stock)
                continue
            fresh = 0 <= (now - cache.received_at).total_seconds() < ttl
            stocks.append(replace(stock,
                                  instrument_type=cache.metadata.instrument_type,
                                  trading_status=cache.metadata.trading_status if fresh else None,
                                  sector_name=cache.metadata.sector_name or stock.sector_name))
        return replace(snapshot, stocks=stocks)
