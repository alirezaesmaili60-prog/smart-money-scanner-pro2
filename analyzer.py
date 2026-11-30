"""Deterministic, in-memory TSE analytics. All monetary outputs are tomans.

The inflow measure is an estimate valued at the latest price, not the actual
consideration paid by individuals. Window inflows value *volume differences*,
so a price change alone never becomes a new cash inflow.

Score components use clamp(x, 0, 1): power/4 (default 25 points), per-capita/100m
(25), base-volume ratio/3.6 (20), inflow (20), positive top-three sector (10).
The inflow weight is split equally between positive daily inflow/10bn and
positive five-minute inflow/1bn. The five component weights are configurable.
These are transparent screening heuristics, not fitted success probabilities.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
import math
import json
from typing import Any
from zoneinfo import ZoneInfo

from domain import MarketSnapshot, StockSnapshot
from signal_quality import assess
from level_one import LevelOne
from confirmation import confirm_level_one
from entry_quality import assess_entry
from accumulation import assess_accumulation

TEHRAN = ZoneInfo("Asia/Tehran")
UTC = timezone.utc
SCORING_VERSION = "heuristic-v1"


@dataclass
class StockMetric:
    timestamp: datetime
    inscode: str
    symbol: str
    sector_code: str
    sector_name: str
    last_price: float
    buyer_power: float | None
    per_capita_buy: float | None
    volume_ratio: float | None
    net_real_inflow: float | None
    smart_score: float
    change_percent: float | None
    inflow_5m: float | None
    inflow_10m: float | None
    queue_status: str
    eligible: bool
    reason: str
    quality: str
    turnover_tomans: float | None = None
    turnover_5m: float | None = None
    turnover_10m: float | None = None
    volume_basis: str = "base_volume"
    scoring_version: str = SCORING_VERSION
    net_real_volume: float | None = None
    average_volume_30d: float | None = None
    volume_ratio_30d: float | None = None
    history_sessions: int = 0
    history_last_session: str | None = None
    history_status: str = "unavailable"
    transfer_risk: str = "unknown"
    transfer_reason: str = "not_assessed"
    signal_confirmation: str = "unavailable"
    assessment_version: str = "supplementary-v1"
    essential_json: str | None = None
    daily_context_json: str | None = None
    same_time_json: str | None = None
    level_one_confirmation: str = "insufficient_data"
    level_one_reasons: str = "not_assessed"
    entry_quality_json: str | None = None
    accumulation_json: str | None = None


@dataclass
class SectorMetric:
    timestamp: datetime
    sector_code: str
    sector_name: str
    total_turnover: float | None
    net_real_inflow: float
    momentum_ratio: float | None
    inflow_5m: float | None
    inflow_10m: float | None
    rank: int = 0
    quality: str = "ok"


@dataclass
class AnalysisResult:
    timestamp: datetime
    stocks: list[StockMetric]
    sectors: list[SectorMetric]
    warming_up: bool


@dataclass
class _Point:
    timestamp: datetime
    buy_volume: float
    sell_volume: float
    total_volume: float
    turnover_rials: float | None
    buy_count: int
    sell_count: int


def _finite(value: Any, *, positive: bool = False) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and (
        value > 0 if positive else value >= 0
    )


def _aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def _clamp(value: float | None, denominator: float) -> float:
    return 0.0 if value is None else min(1.0, max(0.0, value / denominator))


class Analyzer:
    """Maintain rolling cumulative-volume histories without database reads."""

    def __init__(self, settings: Any):
        self.settings = settings
        self.level_one = LevelOne(settings)
        self._history: dict[str, deque[_Point]] = defaultdict(deque)
        self._trading_date = None

    def _freshness(self, snapshot: MarketSnapshot, now: datetime) -> list[str]:
        times = (snapshot.timestamp, snapshot.market_received_at, snapshot.clients_received_at)
        if not _aware(now) or not all(_aware(t) for t in times):
            raise ValueError("All timestamps must be timezone-aware")
        maximum_age = self.settings.max_data_age_seconds
        reasons = []
        if any((now - t).total_seconds() > maximum_age for t in times):
            reasons.append("stale_data")
        if any((t - now).total_seconds() > self.settings.max_source_skew_seconds for t in times):
            reasons.append("future_timestamp")
        if abs((snapshot.market_received_at - snapshot.clients_received_at).total_seconds()) > self.settings.max_source_skew_seconds:
            reasons.append("source_skew")
        return reasons

    @staticmethod
    def _queue(stock: StockSnapshot) -> str:
        if not (
            _finite(stock.upper_limit, positive=True)
            and _finite(stock.best_bid_volume)
            and _finite(stock.best_ask_volume)
            and _finite(stock.best_bid_price, positive=True)
        ):
            return "unknown"
        if stock.best_bid_price > stock.upper_limit + 0.5:
            return "unknown"
        if stock.best_ask_volume > 0 and not _finite(stock.best_ask_price,positive=True):
            return "unknown"
        # Use the actual permitted ceiling, allowing half a rial for rounding.
        at_ceiling = stock.best_bid_price >= stock.upper_limit - 0.5
        executable_ask = (stock.best_ask_volume > 0 and stock.best_ask_price <= stock.upper_limit + 0.5)
        if at_ceiling and stock.best_bid_volume > 0 and not executable_ask:
            return "locked"
        if stock.best_ask_volume > 0 and not executable_ask:
            return "unknown"
        return "clear"

    def _window(self, history: deque[_Point], current: _Point, seconds: int, price: float) -> tuple[float | None, float | None]:
        target = current.timestamp - timedelta(seconds=seconds)
        tolerance = self.settings.window_tolerance_seconds
        baseline = next((point for point in reversed(history) if point.timestamp <= target), None)
        if baseline is None or (target - baseline.timestamp).total_seconds() > tolerance:
            return None, None
        buy_delta = current.buy_volume - baseline.buy_volume
        sell_delta = current.sell_volume - baseline.sell_volume
        volume_delta = current.total_volume - baseline.total_volume
        if min(buy_delta, sell_delta, volume_delta) < 0:
            return None, None
        inflow = (buy_delta - sell_delta) * price / 10
        turnover = None
        if current.turnover_rials is not None and baseline.turnover_rials is not None:
            difference = current.turnover_rials - baseline.turnover_rials
            if difference >= 0:
                turnover = difference / 10
        return inflow, turnover

    def _metric(self, stock: StockSnapshot, timestamp: datetime, shared_errors: list[str], *, analysis_now: datetime | None = None) -> StockMetric:
        quality = list(shared_errors)
        quantities = (stock.total_volume, stock.real_buy_volume, stock.real_sell_volume)
        counts = (stock.real_buy_count, stock.real_sell_count)
        valid = (_finite(stock.last_price, positive=True) and all(_finite(q) for q in quantities)
                 and all(isinstance(count, int) and not isinstance(count, bool) and count >= 0 for count in counts))
        if not valid:
            quality.append("invalid_values")
        if valid and (stock.real_buy_volume > stock.total_volume or stock.real_sell_volume > stock.total_volume):
            quality.append("inconsistent_volumes")
            valid = False
        if valid and ((stock.real_buy_volume > 0 and stock.real_buy_count == 0)
                      or (stock.real_sell_volume > 0 and stock.real_sell_count == 0)):
            quality.append("missing_counts")
            valid = False

        power = per_capita = volume_ratio = net = change = None
        if valid:
            if stock.real_buy_count > 0:
                buy_average = stock.real_buy_volume / stock.real_buy_count
                per_capita = buy_average * stock.last_price / 10
                if stock.real_sell_count > 0 and stock.real_sell_volume > 0:
                    power = buy_average / (stock.real_sell_volume / stock.real_sell_count)
            if _finite(stock.base_volume, positive=True):
                volume_ratio = stock.total_volume / stock.base_volume
            if _finite(stock.previous_close, positive=True):
                change = (stock.last_price / stock.previous_close - 1) * 100
            net = (stock.real_buy_volume - stock.real_sell_volume) * stock.last_price / 10

        turnover_rials = stock.turnover_rials if _finite(stock.turnover_rials) else None
        turnover_tomans = turnover_rials / 10 if turnover_rials is not None else None
        inflow_5m = inflow_10m = turnover_5m = turnover_10m = None
        history = self._history[stock.inscode]
        if valid and not shared_errors:
            point = _Point(timestamp, stock.real_buy_volume, stock.real_sell_volume,
                           stock.total_volume, turnover_rials,
                           stock.real_buy_count, stock.real_sell_count)
            if history and timestamp <= history[-1].timestamp:
                quality.append("out_of_order")
            else:
                if history:
                    previous = history[-1]
                    reset = (point.buy_volume < previous.buy_volume
                             or point.sell_volume < previous.sell_volume
                             or point.total_volume < previous.total_volume
                             or point.buy_count < previous.buy_count
                             or point.sell_count < previous.sell_count
                             or (point.turnover_rials is not None and previous.turnover_rials is not None
                                 and point.turnover_rials < previous.turnover_rials))
                    if reset:
                        history.clear()
                        quality.append("counter_reset")
                inflow_5m, turnover_5m = self._window(history, point, 300, stock.last_price)
                inflow_10m, turnover_10m = self._window(history, point, 600, stock.last_price)
                history.append(point)
                cutoff = timestamp - timedelta(seconds=600 + self.settings.window_tolerance_seconds)
                while history and history[0].timestamp < cutoff:
                    history.popleft()

        instrument = (stock.instrument_type or "").lower()
        if self.settings.universe_strict and instrument not in {"stock", "equity", "common_stock"}:
            quality.append("instrument_unverified")
        status = (stock.trading_status or "").lower()
        if status not in {"active", "trading", "a"}:
            quality.append("not_verified_tradable")
        if not stock.sector_code:
            quality.append("missing_sector")
        symbol_timestamp=timestamp
        if stock.source_timestamp is not None:
            try:
                symbol_timestamp=datetime.fromisoformat(stock.source_timestamp)
                if not _aware(symbol_timestamp) or not -self.settings.max_source_skew_seconds <= (timestamp-symbol_timestamp).total_seconds() <= self.settings.max_data_age_seconds:
                    raise ValueError("Invalid symbol timestamp")
            except (ValueError,TypeError):
                symbol_timestamp=timestamp
                quality.append("invalid_symbol_timestamp")
        queue = self._queue(stock) if valid else "unknown"
        financial_errors=set(quality)-{"instrument_unverified","not_verified_tradable","missing_sector"}
        essential=self.level_one.analyze(stock,symbol_timestamp,valid=valid and not financial_errors)
        daily=stock.daily_context or {"status":"unavailable"}
        same_time=stock.same_time_context or {"same_time_status":"insufficient_data"}
        assessment=assess(stock,valid=valid and not quality)
        confirmation,reasons=confirm_level_one(essential,daily,same_time,quality_ok=not quality,
                                               settings=self.settings,transfer_risk=assessment.transfer_risk)
        entry_now=analysis_now or timestamp
        entry_age=(entry_now-symbol_timestamp).total_seconds()
        entry_fresh=-self.settings.max_source_skew_seconds <= entry_age <= self.settings.max_data_age_seconds
        entry=assess_entry(stock,timestamp=symbol_timestamp,quality_ok=valid and not quality and entry_fresh,
                           queue_status=queue,turnover_5m=turnover_5m,settings=self.settings)
        entry.update(assessed_at=entry_now.isoformat(),source_age_seconds=entry_age,
                     clock_basis="symbol_source" if stock.source_timestamp is not None else "snapshot_fallback",
                     instrument_verified=instrument in {"stock", "equity", "common_stock"},
                     tradable_verified=status in {"active", "trading", "a"})
        if not entry_fresh:
            entry.update(status="invalid",entry_score=None,limits_passed=None)
            entry["reasons"].append("stale_symbol_data" if entry_age>self.settings.max_data_age_seconds else "future_symbol_data")
        elif stock.source_timestamp is None and valid and not quality:
            entry.update(status="unavailable",entry_score=None,limits_passed=None)
            entry["reasons"].append("symbol_clock_unavailable")
        accumulation=assess_accumulation(stock,timestamp=symbol_timestamp,
                     quality_ok=valid and not quality and entry_fresh and stock.source_timestamp is not None,
                     queue_status=queue,settings=self.settings)
        accumulation["assessed_at"]=entry_now.isoformat()
        return StockMetric(
            timestamp=timestamp, inscode=stock.inscode, symbol=stock.symbol,
            sector_code=stock.sector_code, sector_name=stock.sector_name,
            last_price=stock.last_price, buyer_power=power, per_capita_buy=per_capita,
            volume_ratio=volume_ratio, net_real_inflow=net, smart_score=0.0,
            change_percent=change, inflow_5m=inflow_5m, inflow_10m=inflow_10m,
            queue_status=queue, eligible=False, reason="", quality=",".join(dict.fromkeys(quality)) or "ok",
            turnover_tomans=turnover_tomans, turnover_5m=turnover_5m, turnover_10m=turnover_10m,
            net_real_volume=stock.real_buy_volume - stock.real_sell_volume if valid else None,
            **asdict(assessment),
            essential_json=json.dumps(essential,ensure_ascii=False,allow_nan=False),
            daily_context_json=json.dumps(daily,ensure_ascii=False,allow_nan=False),
            same_time_json=json.dumps(same_time,ensure_ascii=False,allow_nan=False),
            level_one_confirmation=confirmation,level_one_reasons=reasons,
            entry_quality_json=json.dumps(entry,ensure_ascii=False,allow_nan=False),
            accumulation_json=json.dumps(accumulation,ensure_ascii=False,allow_nan=False),
        )

    def analyze(self, snapshot: MarketSnapshot, *, now: datetime | None = None) -> AnalysisResult:
        now = now or datetime.now(UTC)
        shared_errors = self._freshness(snapshot, now)
        if not snapshot.stocks:
            raise ValueError("Cannot analyze an empty market snapshot")
        # Reject the whole snapshot before modifying any rolling history.
        seen = set()
        for stock in snapshot.stocks:
            if stock.inscode in seen:
                raise ValueError(f"Duplicate inscode in snapshot: {stock.inscode}")
            seen.add(stock.inscode)
        timestamp = snapshot.timestamp.astimezone(UTC)
        date = timestamp.astimezone(TEHRAN).date()
        if self._trading_date is not None and date < self._trading_date:
            shared_errors.append("out_of_order_day")
        elif date != self._trading_date and not shared_errors:
            self._history.clear()
            self._trading_date = date

        stocks = []
        for stock in snapshot.stocks:
            stocks.append(self._metric(stock, timestamp, shared_errors, analysis_now=now))

        # Tradability controls signals, not sector cash totals: an otherwise valid
        # equity can retain real turnover after being halted. Incomplete financial
        # records are excluded and their sector is visibly marked partial.
        groups: dict[str, list[StockMetric]] = defaultdict(list)
        partial_sectors = set()
        raw_stocks = {stock.inscode: stock for stock in snapshot.stocks}
        for stock in stocks:
            errors = set(stock.quality.split(",")) - {"ok", "not_verified_tradable"}
            if not errors and stock.net_real_inflow is not None:
                groups[stock.sector_code].append(stock)
            else:
                instrument = (raw_stocks[stock.inscode].instrument_type or "").lower()
                if instrument in {"", "stock", "equity", "common_stock"}:
                    partial_sectors.add(stock.sector_code)
        sectors = []
        for code, members in groups.items():
            def complete_sum(name: str) -> float | None:
                values = [getattr(member, name) for member in members]
                return sum(values) if all(value is not None for value in values) else None
            flow5 = complete_sum("inflow_5m")
            flow10 = complete_sum("inflow_10m")
            turnover5 = complete_sum("turnover_5m")
            turnover = complete_sum("turnover_tomans")
            momentum = flow5 / turnover5 if flow5 is not None and turnover5 is not None and turnover5 > 0 else None
            sectors.append(SectorMetric(timestamp, code, members[0].sector_name,
                                        turnover, sum(m.net_real_inflow for m in members),
                                        momentum, flow5, flow10,
                                        quality="partial" if code in partial_sectors else "ok"))
        sectors.sort(key=lambda sector: sector.net_real_inflow, reverse=True)
        for rank, sector in enumerate(sectors, 1):
            sector.rank = rank
        top_sectors = {sector.sector_code for sector in sectors[:3]
                       if sector.net_real_inflow > 0 and sector.quality == "ok"}
        valid_flows = sorted(stock.net_real_inflow for stock in stocks
                             if stock.quality == "ok" and stock.net_real_inflow is not None)
        percentile = None
        if valid_flows:
            # Nearest-rank percentile, including ties at the boundary.
            index = max(0, min(len(valid_flows) - 1, math.ceil(self.settings.exceptional_percentile * len(valid_flows)) - 1))
            percentile = valid_flows[index]

        for stock in stocks:
            top = stock.sector_code in top_sectors
            weights = self.settings.score_weights
            stock.smart_score = round(
                weights[0] * _clamp(stock.buyer_power, 4)
                + weights[1] * _clamp(stock.per_capita_buy, 100_000_000)
                + weights[2] * _clamp(stock.volume_ratio, 3.6)
                + weights[3] / 2 * _clamp(stock.net_real_inflow, 10_000_000_000)
                + weights[3] / 2 * _clamp(stock.inflow_5m, 1_000_000_000)
                + (weights[4] if top else 0), 2)
            standalone = (stock.net_real_inflow is not None and percentile is not None
                          and stock.net_real_inflow >= max(self.settings.exceptional_inflow_min, percentile)
                          and stock.inflow_5m is not None and stock.inflow_5m > 0)
            failures = []
            if stock.quality != "ok":
                failures.append(stock.quality)
            if not top and not standalone:
                failures.append("sector_or_exceptional_inflow")
            for value, minimum, label in (
                (stock.buyer_power, self.settings.buyer_power_min, "buyer_power"),
                (stock.per_capita_buy, self.settings.per_capita_min, "per_capita_buy"),
                (stock.volume_ratio, self.settings.volume_ratio_min, "volume_ratio"),
            ):
                if value is None or value < minimum:
                    failures.append(label)
            if stock.change_percent is None or not self.settings.price_change_min - 1e-9 <= stock.change_percent <= self.settings.price_change_max + 1e-9:
                failures.append("entry_price_range")
            if stock.inflow_5m is None or stock.inflow_5m <= 0:
                failures.append("positive_5m_inflow_required")
            if stock.queue_status == "locked" or (self.settings.strict_queue and stock.queue_status != "clear"):
                failures.append("buy_queue_" + stock.queue_status)
            stock.eligible = not failures
            stock.reason = ";".join(failures) if failures else (
                "top_positive_sector;all_thresholds_passed" if top else "exceptional_standalone_inflow;all_thresholds_passed")

        stocks.sort(key=lambda stock: (stock.net_real_inflow is not None, stock.net_real_inflow or 0), reverse=True)
        warming = any(stock.inflow_5m is None or stock.inflow_10m is None for stock in stocks)
        # Drop histories for symbols absent longer than the useful rolling horizon.
        cutoff = timestamp - timedelta(seconds=600 + self.settings.window_tolerance_seconds)
        if not shared_errors:
            for inscode in list(self._history):
                history = self._history[inscode]
                if not history or history[-1].timestamp < cutoff:
                    del self._history[inscode]
        return AnalysisResult(timestamp, stocks, sectors, warming)
