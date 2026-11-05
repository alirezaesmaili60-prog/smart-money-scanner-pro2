"""Direct, local-only TSETMC legacy transport and isolated parsers.

The synthetic fixtures test the documented column contract, not current live
availability. A schema change is a visible error rather than invented metrics.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import math
import random
import time as monotime
from typing import Callable
from zoneinfo import ZoneInfo

import httpx

from domain import EQUITY_ID_PREFIXES, MarketSnapshot, StockSnapshot
from source_clock import SourceClockError,clock_reference

TEHRAN = ZoneInfo("Asia/Tehran")


class FetchError(RuntimeError):
    """An acquisition cycle failed; retain the last successful snapshot."""


class PayloadError(FetchError):
    """Empty, malformed, or unsupported source data."""


class StaleDataError(FetchError):
    """Payloads are stale or too far apart to safely combine."""


@dataclass(frozen=True)
class MarketRow:
    inscode: str
    symbol: str
    sector_code: str
    last_price: float
    previous_close: float
    total_volume: float
    base_volume: float
    turnover_rials: float
    upper_limit: float | None
    source_time: time
    instrument_type: str | None = None
    trade_count: int | None = None
    shares_outstanding: float | None = None
    day_high_price: float | None = None
    day_low_price: float | None = None


@dataclass(frozen=True)
class ClientRow:
    real_buy_count: int
    real_buy_volume: float
    real_sell_count: int
    real_sell_volume: float
    institutional_buy_volume: float | None = None
    institutional_sell_volume: float | None = None
    institutional_buy_count: int | None = None
    institutional_sell_count: int | None = None


@dataclass(frozen=True)
class OrderBookRow:
    best_bid_volume: float
    best_ask_volume: float
    best_bid_price: float
    best_ask_price: float


def market_clock_diagnostics(market, clients, received_at, settings, *, reference_at=None):
    """Classify every source clock before choosing a joined snapshot timestamp.

    An unrelated instrument with an afternoon/future clock must not reject
    correctly timed instruments. Each included row still meets both age limits.
    """
    reference_at=reference_at or received_at
    local = reference_at.astimezone(TEHRAN)
    offset=reference_at-received_at
    eligible = {}
    ages = []
    fresh = future = stale = matched = 0
    for code, row in market.items():
        at = datetime.combine(local.date(), row.source_time, TEHRAN).astimezone(timezone.utc)
        age = (reference_at - at).total_seconds()
        ages.append((at, age))
        matched += int(code in clients)
        if age < -settings.max_source_skew_seconds:
            future += 1
        elif age > settings.max_data_age_seconds:
            stale += 1
        else:
            fresh += 1
            if code in clients:
                eligible[code] = at-offset
    latest = max(ages, default=None)
    summary = {"received_at": received_at.isoformat(), "tehran_at_reception": received_at.astimezone(TEHRAN).isoformat(),
               "reference_at":reference_at.isoformat(),"tehran_reference_time":local.isoformat(),
               "clock_offset_seconds":offset.total_seconds(),
               "market_rows": len(market), "matched_rows": matched, "fresh_rows": fresh,
               "fresh_matched_rows": len(eligible), "stale_rows": stale, "future_rows": future,
               "max_heven": latest[0].astimezone(TEHRAN).strftime("%H:%M:%S") if latest else None,
               "max_heven_age_seconds": latest[1] if latest else None,
               "max_data_age_seconds": settings.max_data_age_seconds,
               "max_source_skew_seconds": settings.max_source_skew_seconds}
    return eligible, summary


def _body(payload: str) -> str:
    payload = payload.strip().lstrip("\ufeff")
    lower = payload.lower()
    if not payload:
        raise PayloadError("Empty TSETMC payload (market may be closed)")
    if "<html" in lower or "<!doctype" in lower or "<title" in lower:
        raise PayloadError("TSETMC returned HTML instead of market data")
    return payload


def _number(value: str, name: str) -> float:
    try:
        result = float(value)
    except (ValueError, TypeError) as exc:
        raise PayloadError(f"Invalid numeric field: {name}") from exc
    if not math.isfinite(result) or result < 0:
        raise PayloadError(f"Invalid nonnegative field: {name}")
    return result


def _count(value: str, name: str) -> int:
    number = _number(value, name)
    if number != int(number):
        raise PayloadError(f"Noninteger count: {name}")
    return int(number)


def _source_time(value: str) -> time:
    try:
        padded = str(int(value)).zfill(6)
        if len(padded) != 6:
            raise ValueError
        return time(int(padded[:2]), int(padded[2:4]), int(padded[4:]))
    except ValueError as exc:
        raise PayloadError("Invalid HEven source clock") from exc


def parse_market_watch(payload: str) -> dict[str, MarketRow]:
    """Parse full legacy rows: id, ISIN, symbol, name, HEven, ..., CS.

    Locate the full-instrument section by its structure rather than a guessed
    section number. Incremental/delta-only payloads are deliberately unsupported.
    """
    payload = _body(payload)
    result: dict[str, MarketRow] = {}
    for section in payload.split("@"):
        records = [[part.strip() for part in record.strip().split(",")]
                   for record in section.split(";") if record.strip()]
        if not any(len(fields) >= 22 for fields in records):
            continue
        for fields in records:
            if len(fields) < 22:
                raise PayloadError("Incomplete full-instrument market row")
            if not fields[0].isdigit():
                raise PayloadError("Unsupported market instrument identifier")
            if not fields[1] or not fields[2] or not fields[18]:
                raise PayloadError("Market row lacks identity, symbol, or CS")
            inscode = fields[0]
            if inscode in result:
                raise PayloadError("Duplicate full market instrument row")
            upper = _number(fields[19], "upper_limit")
            # Observed full 26-column contract: column 22 is YVal. Require its
            # matching common-share ID prefix; never infer tradability.
            instrument_type = None
            if len(fields) == 26 and fields[22].isdigit():
                prefix = EQUITY_ID_PREFIXES.get(fields[22])
                instrument_type = "equity" if prefix and fields[1].startswith(prefix) else "unsupported"
            result[inscode] = MarketRow(
                inscode=inscode,
                symbol=fields[2],
                sector_code=fields[18],
                last_price=_number(fields[7], "last_price"),
                previous_close=_number(fields[13], "previous_close"),
                total_volume=_number(fields[9], "total_volume"),
                base_volume=_number(fields[15], "base_volume"),
                turnover_rials=_number(fields[10], "turnover_rials"),
                upper_limit=upper or None,
                source_time=_source_time(fields[4]),
                instrument_type=instrument_type,
                trade_count=_count(fields[8], "trade_count"),
                shares_outstanding=_number(fields[21], "shares_outstanding"),
                day_high_price=_number(fields[12], "day_high_price"),
                day_low_price=_number(fields[11], "day_low_price"),
            )
    if not result:
        raise PayloadError("No full legacy market rows; endpoint/schema may have changed")
    return result


def parse_client_types(payload: str) -> dict[str, ClientRow]:
    """Parse id,buy-count-real,buy-count-legal,buy-vol-real,buy-vol-legal,
    sell-count-real,sell-count-legal,sell-vol-real,sell-vol-legal.
    """
    payload = _body(payload)
    result: dict[str, ClientRow] = {}
    for record in payload.split(";"):
        if not record.strip():
            continue
        fields = [part.strip() for part in record.split(",")]
        if len(fields) != 9 or not fields[0].isdigit():
            raise PayloadError("Unsupported ClientTypeAll row schema")
        if fields[0] in result:
            raise PayloadError("Duplicate client-type instrument row")
        # Validate the institutional fields too, even though scoring uses real clients.
        for index in (1, 2, 5, 6):
            _count(fields[index], "client_count")
        for index in (3, 4, 7, 8):
            _number(fields[index], "client_volume")
        result[fields[0]] = ClientRow(
            real_buy_count=_count(fields[1], "real_buy_count"),
            real_buy_volume=_number(fields[3], "real_buy_volume"),
            real_sell_count=_count(fields[5], "real_sell_count"),
            real_sell_volume=_number(fields[7], "real_sell_volume"),
            institutional_buy_volume=_number(fields[4], "institutional_buy_volume"),
            institutional_sell_volume=_number(fields[8], "institutional_sell_volume"),
            institutional_buy_count=_count(fields[2], "institutional_buy_count"),
            institutional_sell_count=_count(fields[6], "institutional_sell_count"),
        )
    if not result:
        raise PayloadError("No client-type rows")
    return result


def parse_orderbook(payload: str) -> dict[str, OrderBookRow]:
    """Return the best bid/ask from legacy eight-column depth rows.

    Contract: inscode,rank,count,count,bid-price,ask-price,bid-volume,ask-volume.
    Count-column ordering is irrelevant here. Missing book is unknown, not zero.
    """
    result: dict[str, OrderBookRow] = {}
    for section in _body(payload).split("@"):
        for record in section.split(";"):
            fields = [part.strip() for part in record.strip().split(",")]
            if len(fields) != 8 or not fields[0].isdigit():
                continue
            rank = _count(fields[1], "book_rank")
            if rank < 1 or rank > 5:
                raise PayloadError("Unsupported orderbook rank")
            for value in fields[2:]:
                _number(value, "book_field")
            if rank == 1:
                if fields[0] in result:
                    raise PayloadError("Duplicate best orderbook row")
                result[fields[0]] = OrderBookRow(
                    best_bid_volume=_number(fields[6], "best_bid_volume"),
                    best_ask_volume=_number(fields[7], "best_ask_volume"),
                    best_bid_price=_number(fields[4], "best_bid_price"),
                    best_ask_price=_number(fields[5], "best_ask_price"),
                )
    return result


class TSEFetcher:
    """One pooled HTTP client; environment proxies are intentionally ignored."""

    def __init__(self, settings, *, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.settings = settings
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._client = httpx.AsyncClient(
            trust_env=False, verify=True, timeout=settings.timeout_seconds,
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                "Accept": "text/plain, */*;q=0.8",
                "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.5",
                "Connection": "keep-alive",
            }, transport=transport,
        )
        self._fingerprint: str | None = None
        self._last_change: datetime | None = None
        self._cooldown_until: dict[str, datetime] = {}
        self.last_diagnostics: dict = {}
        self._response_clocks = {}

    async def close(self) -> None:
        await self._client.aclose()

    def _retry_delay(self, response: httpx.Response | None, attempt: int) -> float:
        delay = self.settings.backoff_seconds * (2 ** attempt) + random.uniform(0, 0.5)
        if response is not None:
            raw = response.headers.get("Retry-After")
            if raw:
                try:
                    delay = max(delay, float(raw))
                except ValueError:
                    try:
                        retry_at = parsedate_to_datetime(raw)
                        delay = max(delay, (retry_at - self._clock()).total_seconds())
                    except (ValueError, TypeError, OverflowError):
                        pass
        return max(0.0, delay)

    async def _get(self, url: str) -> tuple[str, datetime]:
        cooldown = self._cooldown_until.get(url)
        if cooldown is not None and self._clock() < cooldown:
            raise FetchError("TSETMC endpoint is in Retry-After cooldown")
        attempts = max(1, int(self.settings.retry_attempts))
        for attempt in range(attempts):
            response = None
            try:
                started=monotime.monotonic()
                response = await self._client.get(url, follow_redirects=False)
                if response.status_code in {408, 425, 429, 500, 502, 503, 504}:
                    delay = self._retry_delay(response, attempt)
                    # Respect long server cooldowns without freezing the local
                    # engine or shutdown for minutes/hours. Subsequent polls
                    # also honor this deadline and perform no early requests.
                    if delay > 30:
                        self._cooldown_until[url] = self._clock() + timedelta(seconds=delay)
                        raise FetchError("TSETMC requested a long Retry-After cooldown")
                    if attempt + 1 < attempts:
                        await asyncio.sleep(delay)
                        continue
                response.raise_for_status()
                received=self._clock()
                try:
                    self._response_clocks[url]=clock_reference(response.headers,received,self.settings,elapsed_seconds=monotime.monotonic()-started)
                except SourceClockError as exc:
                    raise StaleDataError(str(exc)) from exc
                return _body(response.text), received
            except httpx.TransportError as exc:
                if attempt + 1 == attempts:
                    raise FetchError(f"TSETMC connection failed after {attempts} attempt(s): {type(exc).__name__}") from exc
                await asyncio.sleep(self._retry_delay(None, attempt))
            except httpx.HTTPStatusError as exc:
                raise FetchError(f"TSETMC HTTP {exc.response.status_code}; check endpoint and local access") from exc
        raise FetchError("TSETMC attempts exhausted")

    async def fetch(self) -> MarketSnapshot:
        self.last_diagnostics = {}
        tasks = [asyncio.create_task(self._get(url)) for url in
                 (self.settings.market_url, self.settings.client_url)]
        try:
            (market_text, market_at), (clients_text, clients_at) = await asyncio.gather(*tasks)
        except BaseException:
            # An early failure must not leave a partner request retrying in the
            # background after the engine has started its next polling cycle.
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        if abs((market_at - clients_at).total_seconds()) > self.settings.max_source_skew_seconds:
            raise StaleDataError("Market and client snapshots arrived too far apart")
        market = parse_market_watch(market_text)
        clients = parse_client_types(clients_text)
        book = parse_orderbook(market_text)
        fingerprint = hashlib.sha256(market_text.encode()).hexdigest()
        if fingerprint != self._fingerprint:
            self._fingerprint, self._last_change = fingerprint, market_at
        elif self._last_change is not None and (market_at - self._last_change).total_seconds() > self.settings.max_data_age_seconds:
            raise StaleDataError("Unchanged market payload exceeded freshness limit")

        # HEven contains no date. These checks are intraday freshness checks,
        # not proof of the exchange's source trading date.
        reference=self._response_clocks[self.settings.market_url]
        client_reference=self._response_clocks[self.settings.client_url]
        if abs(reference.offset_seconds-client_reference.offset_seconds)>self.settings.max_source_skew_seconds:
            raise StaleDataError("Market/client provider clocks are inconsistent")
        eligible, self.last_diagnostics = market_clock_diagnostics(market, clients, market_at, self.settings,reference_at=reference.reference_at)
        self.last_diagnostics["clock_source"]=reference.mode
        if not eligible:
            if not self.last_diagnostics["matched_rows"]:
                raise PayloadError("No matching instruments between market and client data")
            raise StaleDataError("No fresh matched HEven rows; "
                                 f"stale={self.last_diagnostics['stale_rows']}, "
                                 f"future={self.last_diagnostics['future_rows']}, "
                                 f"Tehran clock={self.last_diagnostics['tehran_at_reception']}")
        source_at = max(eligible.values())
        stocks = []
        for inscode, row in market.items():
            client = clients.get(inscode)
            if client is None or inscode not in eligible:
                continue
            best = book.get(inscode)
            stocks.append(StockSnapshot(
                inscode=inscode, symbol=row.symbol,
                sector_code=row.sector_code, sector_name=row.sector_code,
                last_price=row.last_price, previous_close=row.previous_close,
                total_volume=row.total_volume, base_volume=row.base_volume,
                real_buy_volume=client.real_buy_volume, real_buy_count=client.real_buy_count,
                real_sell_volume=client.real_sell_volume, real_sell_count=client.real_sell_count,
                turnover_rials=row.turnover_rials, upper_limit=row.upper_limit,
                institutional_buy_volume=client.institutional_buy_volume,
                institutional_sell_volume=client.institutional_sell_volume,
                institutional_buy_count=client.institutional_buy_count,
                institutional_sell_count=client.institutional_sell_count,
                trade_count=row.trade_count, shares_outstanding=row.shares_outstanding,
                day_high_price=row.day_high_price,day_low_price=row.day_low_price,
                best_ask_volume=best.best_ask_volume if best else None,
                best_bid_volume=best.best_bid_volume if best else None,
                best_bid_price=best.best_bid_price if best else None,
                best_ask_price=best.best_ask_price if best else None,
                source_timestamp=eligible[inscode].isoformat(),
                instrument_type=row.instrument_type, trading_status=None,
            ))
        if not stocks:
            raise PayloadError("No fresh matching instruments between market and client data")
        return MarketSnapshot(timestamp=source_at, stocks=stocks,
                              market_received_at=market_at, clients_received_at=clients_at,
                              source="live",clock_info=reference.descriptor())
