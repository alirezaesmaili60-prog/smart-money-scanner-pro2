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
import time as monotime
from zoneinfo import ZoneInfo

import httpx

from domain import EQUITY_ID_PREFIXES, MarketSnapshot, StockSnapshot
from source_clock import SourceClockError,clock_reference

TEHRAN = ZoneInfo("Asia/Tehran")
LOGGER = logging.getLogger(__name__)
ENDPOINT = "https://cdn.tsetmc.com/api/Instrument/GetInstrumentInfo/{}"
# Route signatures verified in the public tsetmc 0.70.2 client source:
# Instrument.closing_price_info and InstrumentOnDate.states.
CLOSING_INFO_ENDPOINT = "https://cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceInfo/{}"
STATE_ENDPOINT = "https://cdn.tsetmc.com/api/MarketData/GetInstrumentState/{}/{}"


class EnrichmentError(ValueError):
    """Unsupported or inconsistent metadata; no tradability is inferred."""


@dataclass(frozen=True)
class InstrumentMetadata:
    instrument_type: str
    trading_status: str | None
    state_changed_at: datetime | None
    sector_name: str | None = None


@dataclass(frozen=True)
class _CacheEntry:
    metadata: InstrumentMetadata
    received_at: datetime
    classification_day: date
    normalized_symbol: str
    separate_state: bool = False
    sector_code: str | None = None


def _symbol(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).replace("ي", "ی").replace("ك", "ک").replace("\u200c", "").split())


def _state_event(state, inscode):
    if not isinstance(state, dict):
        raise EnrichmentError("Missing instrument state")
    if state.get("insCode") is not None and str(state["insCode"]) != inscode:
        raise EnrichmentError("Instrument state identity mismatch")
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
    return state_code.strip(), changed_at


def parse_instrument_state(payload, inscode, now, future_tolerance_seconds=15):
    """Select latest dated state event; never fall back to an older active event."""
    if not isinstance(payload, dict):
        raise EnrichmentError("Missing instrumentState response")
    states = payload.get("instrumentState")
    if isinstance(states, dict):
        states = [states]
    if not isinstance(states, list) or not states:
        raise EnrichmentError("Missing instrument state events")
    events = [_state_event(state, inscode) for state in states]
    changed_at = max(at for _, at in events)
    if changed_at > now + timedelta(seconds=future_tolerance_seconds):
        raise EnrichmentError("Future state-change timestamp")
    codes = {code for code, at in events if at == changed_at}
    if len(codes) != 1:
        raise EnrichmentError("Conflicting latest instrument state events")
    state_code = codes.pop()
    return ("active" if state_code == "A" else "halted"), changed_at


def parse_closing_price_state(payload, inscode, now, future_tolerance_seconds=15, *,
                              allow_request_bound_placeholder=False, expected_stock=None,max_data_age_seconds=90):
    if not isinstance(payload,dict) or not isinstance(payload.get("closingPriceInfo"),dict):
        raise EnrichmentError("Missing closingPriceInfo object")
    info=payload["closingPriceInfo"]
    raw_id=info.get("insCode")
    placeholder=raw_id is None or (not isinstance(raw_id,bool) and str(raw_id)=="0")
    if not placeholder and (isinstance(raw_id,bool) or str(raw_id) != inscode):
        raise EnrichmentError("Closing-price instrument identity mismatch")
    if placeholder:
        if (not allow_request_bound_placeholder or expected_stock is None or expected_stock.inscode!=inscode
                or not _positive(expected_stock.previous_close)):
            raise EnrichmentError("Placeholder identity requires verified request and market reference")
        yesterday=info.get("priceYesterday")
        if not _positive(yesterday) or abs(yesterday-expected_stock.previous_close)>.5:
            raise EnrichmentError("Closing-price market reference mismatch")
    state=info.get("instrumentState")
    if not isinstance(state,dict):
        raise EnrichmentError("Missing current instrument state")
    if isinstance(state.get("dEven"),bool) or isinstance(state.get("hEven"),bool):
        raise EnrichmentError("Invalid current-state event timestamp")
    undated=state.get("dEven")==0 and state.get("hEven")==0
    if placeholder or undated:
        # The captured current-state response uses placeholder event dates. Its
        # status is accepted only on a fresh, dated current quote, not assigned
        # a fabricated state-change timestamp.
        _,updated=_state_event({"dEven":info.get("finalLastDate",info.get("dEven")),
                                "hEven":info.get("lastHEven",info.get("hEven")),"cEtaval":"FRAME"},inscode)
        age=(now-updated).total_seconds()
        if updated.astimezone(TEHRAN).date()!=now.astimezone(TEHRAN).date() or age>max_data_age_seconds or age < -future_tolerance_seconds:
            raise EnrichmentError("Current-state quote timestamp is stale or future")
    if undated:
        if state.get("insCode") is not None and str(state["insCode"]) not in {"0",inscode}:
            raise EnrichmentError("Instrument state identity mismatch")
        code=state.get("cEtaval")
        if not isinstance(code,str) or not code.strip():
            raise EnrichmentError("Missing current instrument state code")
        return ("active" if code.strip()=="A" else "halted"),None
    return parse_instrument_state({"instrumentState":state},inscode,now,future_tolerance_seconds)


def parse_instrument_info(payload: dict, stock: StockSnapshot, now: datetime,
                          future_tolerance_seconds: float = 15) -> InstrumentMetadata:
    """Identity/classification are independent of the separate state API."""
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
    yval = str(int(yval))
    if yval in EQUITY_ID_PREFIXES and info.get("instrumentID") is not None:
        if not isinstance(info["instrumentID"],str) or not info["instrumentID"].startswith(EQUITY_ID_PREFIXES[yval]):
            raise EnrichmentError("Instrument classification/identifier mismatch")
    trading_status = changed_at = None
    if info.get("instrumentState") is not None:
        trading_status, changed_at = parse_instrument_state({"instrumentState":info["instrumentState"]},stock.inscode,now,future_tolerance_seconds)
    sector = info.get("sector")
    if isinstance(sector,dict) and sector.get("cSecVal") is not None and stock.sector_code:
        if str(sector["cSecVal"]).strip() != stock.sector_code.strip():
            raise EnrichmentError("Instrument sector identity mismatch")
    sector_name = sector.get("lSecVal") if isinstance(sector, dict) else None
    if not isinstance(sector_name, str) or not sector_name.strip():
        sector_name = None
    return InstrumentMetadata(
        instrument_type="equity" if yval in EQUITY_ID_PREFIXES else "other",
        trading_status=trading_status,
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
        self._priority_codes: set[str] = set()
        self._priority_rank: dict[str,int] = {}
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

    def prioritize(self,codes):
        """Refresh active/new-route candidates while reserving budget for discovery."""
        values=list(dict.fromkeys(str(code) for code in codes if str(code).isdigit()))
        self._priority_codes=set(values)
        self._priority_rank={code:index for index,code in enumerate(values)}

    def _candidate(self, stock: StockSnapshot) -> bool:
        if stock.instrument_type in {"other", "unsupported"}:
            return False
        values=(stock.last_price, stock.previous_close, stock.total_volume,
                                                  stock.real_buy_volume, stock.real_buy_count,
                                                  stock.real_sell_volume, stock.real_sell_count)
        if not getattr(self.settings,'opportunity_engine_enabled',False):values=values+(stock.base_volume,)
        if not all(_positive(value) for value in values):
            return False
        if max(stock.real_buy_volume, stock.real_sell_volume) > stock.total_volume:
            return False
        power = (stock.real_buy_volume / stock.real_buy_count) / (stock.real_sell_volume / stock.real_sell_count)
        per_capita = stock.real_buy_volume * stock.last_price / stock.real_buy_count / 10
        change = (stock.last_price / stock.previous_close - 1) * 100
        if getattr(self.settings,'opportunity_engine_enabled',False):
            # Detection is independent of nominal order size, base volume and
            # the old +3% price gate. Tradability is still verified by HTTPS.
            return power>=self.settings.buyer_power_min and stock.real_buy_volume>stock.real_sell_volume
        return (power >= self.settings.buyer_power_min
                and per_capita >= self.settings.per_capita_min
                and stock.total_volume / stock.base_volume >= self.settings.volume_ratio_min
                and self.settings.price_change_min <= change <= self.settings.price_change_max
                and stock.real_buy_volume > stock.real_sell_volume)

    async def _get_json(self, url):
        if self._cooldown_until is not None and self._clock() < self._cooldown_until:
            raise EnrichmentError("Official endpoint is in cooldown")
        attempts = max(1, int(self.settings.retry_attempts))
        for attempt in range(attempts):
            response = None
            try:
                started=monotime.monotonic()
                response = await self._client.get(url, follow_redirects=False)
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
                reference=clock_reference(response.headers,received_at,self.settings,elapsed_seconds=monotime.monotonic()-started)
                return response.json(), received_at,reference
            except httpx.TransportError:
                if attempt + 1 == attempts:
                    raise
                await asyncio.sleep(self.settings.backoff_seconds * 2 ** attempt + random.uniform(0, .5))
        raise EnrichmentError("Official metadata retries exhausted")

    async def _request(self, stock: StockSnapshot) -> _CacheEntry:
        if not stock.inscode.isdigit():
            raise EnrichmentError("Invalid instrument code")
        prior=self._cache.get(stock.inscode)
        reusable=(prior is not None and prior.separate_state and prior.normalized_symbol==_symbol(stock.symbol)
                  and prior.sector_code==stock.sector_code
                  and prior.classification_day==self._clock().astimezone(TEHRAN).date())
        if reusable:
            metadata=replace(prior.metadata,trading_status=None,state_changed_at=None)
            received_at=self._clock()
        else:
            payload, received_at,reference = await self._get_json(ENDPOINT.format(stock.inscode))
            metadata = parse_instrument_info(payload, stock, reference.reference_at, self.settings.max_source_skew_seconds)
            if metadata.state_changed_at is not None:
                metadata=replace(metadata,state_changed_at=reference.normalize(metadata.state_changed_at))
        separate=metadata.instrument_type=='equity' and metadata.trading_status is None
        # Preserve validated classification even if the separate state request
        # fails. Its status remains None; old tradability is never fabricated.
        partial = _CacheEntry(metadata, received_at, received_at.astimezone(TEHRAN).date(), _symbol(stock.symbol),separate,stock.sector_code)
        self._cache[stock.inscode] = partial
        if metadata.instrument_type == "equity" and metadata.trading_status is None:
            try:
                state_payload,received_at,reference=await self._get_json(CLOSING_INFO_ENDPOINT.format(stock.inscode))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 404:
                    raise
                day=self._clock().astimezone(TEHRAN).strftime("%Y%m%d")
                state_payload,received_at,reference=await self._get_json(STATE_ENDPOINT.format(stock.inscode,day))
                status,changed=parse_instrument_state(state_payload,stock.inscode,reference.reference_at,self.settings.max_source_skew_seconds)
            else:
                status,changed=parse_closing_price_state(state_payload,stock.inscode,reference.reference_at,self.settings.max_source_skew_seconds,
                            allow_request_bound_placeholder=True,expected_stock=stock,max_data_age_seconds=self.settings.max_data_age_seconds)
            metadata = replace(metadata,trading_status=status,state_changed_at=reference.normalize(changed) if changed is not None else None)
        return _CacheEntry(metadata,received_at,received_at.astimezone(TEHRAN).date(),_symbol(stock.symbol),separate,stock.sector_code)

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
            if ((stock.instrument_type or '').lower() in {'other','unsupported'} or
                    cache and cache.sector_code is not None and cache.sector_code!=stock.sector_code):
                self._cache.pop(stock.inscode,None)
                self._attempted_at.pop(stock.inscode,None)
                cache=None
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
        budget=self.settings.enrichment_max_per_cycle
        selected=candidates[:budget]
        if self._priority_codes and budget>1:
            preferred=[s for s in candidates if s.inscode in self._priority_codes]
            preferred.sort(key=lambda stock:self._priority_rank[stock.inscode])
            # At least one slot (40% with the default five) remains available
            # for rotation. No expired active status is carried forward.
            reserved=min(len(preferred),max(1,budget-int(math.ceil(budget*.4))))
            selected=preferred[:reserved]
            chosen={s.inscode for s in selected}
            rest=[s for s in candidates if s.inscode not in chosen]
            selected+=rest[:budget-len(selected)]
        semaphore = asyncio.Semaphore(self.settings.enrichment_concurrency)

        async def update(stock):
            async with semaphore:
                self._attempted_at[stock.inscode] = self._clock()
                try:
                    self._cache[stock.inscode] = await self._request(stock)
                except (httpx.HTTPError, ValueError, TypeError, OverflowError) as exc:
                    self.error_count += 1
                    self.last_error_count += 1
                    if isinstance(exc, (EnrichmentError,SourceClockError)):
                        reason = str(exc)  # Parser errors contain fixed public descriptions only.
                    elif isinstance(exc, httpx.HTTPStatusError):
                        reason = f"HTTP {exc.response.status_code}"
                    elif isinstance(exc, httpx.TransportError):
                        reason = type(exc).__name__
                    else:
                        reason = "Invalid API JSON/schema"
                    self.last_errors.append({"inscode":stock.inscode,"reason":reason})
                    LOGGER.warning("Official instrument enrichment failed for %s: %s; remains unverified",stock.inscode,reason)

        await asyncio.gather(*(update(stock) for stock in selected))
        now = self._clock()
        stocks = []
        sector_names = {}
        for stock in snapshot.stocks:
            cache = self._cache.get(stock.inscode)
            if cache is None or cache.classification_day != now.astimezone(TEHRAN).date():
                stocks.append(stock)
                continue
            fresh = 0 <= (now - cache.received_at).total_seconds() < ttl
            if cache.metadata.sector_name:
                sector_names[stock.sector_code] = cache.metadata.sector_name
            stocks.append(replace(stock,
                                  instrument_type=cache.metadata.instrument_type,
                                  trading_status=cache.metadata.trading_status if fresh else None,
                                  sector_name=cache.metadata.sector_name or stock.sector_name))
        stocks = [replace(stock,sector_name=sector_names.get(stock.sector_code,stock.sector_name)) for stock in stocks]
        return replace(snapshot, stocks=stocks)
