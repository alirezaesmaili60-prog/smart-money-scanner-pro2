"""Local, deterministic essential-flow metrics and conservative intraday continuity.

Money estimates use the current last price and are reported in tomans. Changes
in flow always value differences of cumulative volumes at one current price;
repricing the same holdings never becomes a new inflow. The caller supplies
``valid=False`` for stale/future/unverified input; this module does not access a
wall clock, endpoints, or persistence and therefore replays deterministically.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta
import math
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
VERSION = "level-one-v1"


def _number(value, *, positive=False):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and (value > 0 if positive else value >= 0))


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


@dataclass(frozen=True)
class _Point:
    at: datetime
    buy: float
    sell: float
    volume: float
    buy_count: int
    sell_count: int
    turnover: float | None
    power: float | None
    price: float
    institutional_buy: float | None
    institutional_sell: float | None
    institutional_buy_count: int | None
    institutional_sell_count: int | None


def _empty():
    return dict(
        version=VERSION, status="unavailable", errors=[], institutional_status="unavailable",
        real_net_inflow=None, institutional_net_inflow=None,
        per_capita_buy=None, per_capita_sell=None, buyer_power=None,
        buyer_seller_count_ratio=None, real_buy_share=None, institutional_buy_share=None,
        real_sell_share=None, institutional_sell_share=None, inflow_turnover_ratio=None,
        turnover_tomans=None, market_cap_tomans=None, inflow_market_cap_ratio=None,
        inflow_free_float_ratio=None, market_cap_status="unavailable", free_float_status="unavailable",
        average_trade_volume=None, average_trade_value=None,
        buyer_power_change_5m=None, buyer_power_growth_5m_percent=None,
        price_return_5m_percent=None, inflow_5m=None, institutional_inflow_5m=None,
        positive_inflow_cycles=0, positive_institutional_cycles=0,
        sustained_inflow_seconds=0.0, sustained_inflow=None,
        continuity_status="warming_up",
    )


class LevelOne:
    """Track observed positive intervals, never infer positivity between snapshots.

    ``confirmation_cycles`` counts strictly positive consecutive *intervals*, so
    three intervals need four observations. A zero/outflow interval, missing
    source, duplicate, reset or excessive gap cannot count toward confirmation.
    """
    def __init__(self, settings):
        self.cycles = getattr(settings, "confirmation_cycles", 3)
        self.max_gap = getattr(settings, "continuity_max_gap_seconds", 75.0)
        self.window_tolerance = getattr(settings, "window_tolerance_seconds", 75.0)
        if not _count(self.cycles) or self.cycles < 1:
            raise ValueError("confirmation_cycles must be a positive integer")
        if not _number(self.max_gap, positive=True) or not _number(self.window_tolerance, positive=True):
            raise ValueError("Continuity gap and window tolerance must be positive")
        self.history = defaultdict(deque)
        self.streaks = {}
        self._day = None
        self._interrupted = set()

    def _interrupt(self, code):
        self.streaks[code] = (0, 0, None)

    def analyze(self, stock, timestamp, *, valid=True):
        if (not isinstance(timestamp, datetime) or timestamp.tzinfo is None
                or timestamp.utcoffset() is None):
            raise ValueError("Timestamp must be timezone-aware")
        out = _empty()
        day = timestamp.astimezone(TEHRAN).date()
        code = stock.inscode
        if self._day is not None and day < self._day:
            out.update(status="invalid", errors=["out_of_order_day"], continuity_status="out_of_order")
            return out
        if not valid:
            self._interrupt(code)
            self._interrupted.add(code)
            out.update(status="invalid", errors=["invalid_source"], continuity_status="invalid_source")
            return out
        if day != self._day:
            self.history.clear()
            self.streaks.clear()
            self._interrupted.clear()
            self._day = day
        history = self.history[code]
        if history and timestamp <= history[-1].at:
            # A duplicate/nonmonotonic source is a continuity interruption. Keep
            # chronological financial history, but do not bridge the bad cycle.
            self._interrupt(code)
            self._interrupted.add(code)
            out.update(status="invalid", errors=["out_of_order"], continuity_status="out_of_order")
            return out
        errors = []
        quantities = (stock.total_volume, stock.real_buy_volume, stock.real_sell_volume)
        if not (_number(stock.last_price, positive=True) and all(_number(v) for v in quantities)
                and _count(stock.real_buy_count) and _count(stock.real_sell_count)):
            errors.append("invalid_real_values")
        elif (max(stock.real_buy_volume, stock.real_sell_volume) > stock.total_volume
              or (stock.real_buy_volume > 0 and stock.real_buy_count == 0)
              or (stock.real_sell_volume > 0 and stock.real_sell_count == 0)):
            errors.append("inconsistent_real_values")
        institutional = [getattr(stock, name, None) for name in (
            "institutional_buy_volume", "institutional_sell_volume",
            "institutional_buy_count", "institutional_sell_count")]
        ibuy, isell, ibuy_count, isell_count = institutional
        supplied = [value is not None for value in institutional]
        institutional_ok = all(supplied)
        if any(supplied) and not all(supplied):
            out["institutional_status"] = "incomplete"
        if institutional_ok:
            institutional_ok = (_number(ibuy) and _number(isell)
                                 and _count(ibuy_count) and _count(isell_count))
            if institutional_ok and not errors:
                tolerance = max(1.0, stock.total_volume * 1e-6)
                institutional_ok = (
                    abs(stock.real_buy_volume + ibuy - stock.total_volume) <= tolerance
                    and abs(stock.real_sell_volume + isell - stock.total_volume) <= tolerance
                    and not (ibuy > 0 and ibuy_count == 0)
                    and not (isell > 0 and isell_count == 0))
            if not institutional_ok:
                errors.append("inconsistent_institutional_values")
                out["institutional_status"] = "invalid"
            else:
                out["institutional_status"] = "ok"
        if errors:
            self._interrupt(code)
            self._interrupted.add(code)
            out.update(status="invalid", errors=errors, continuity_status="invalid_values")
            return out
        price = stock.last_price
        buy_avg = stock.real_buy_volume / stock.real_buy_count if stock.real_buy_count else None
        sell_avg = stock.real_sell_volume / stock.real_sell_count if stock.real_sell_count else None
        power = buy_avg / sell_avg if buy_avg is not None and sell_avg is not None and sell_avg > 0 else None
        net_volume = stock.real_buy_volume - stock.real_sell_volume
        turnover = stock.turnover_rials if _number(stock.turnover_rials) else None
        out.update(
            status="ok" if institutional_ok else "partial",
            real_net_inflow=net_volume * price / 10,
            institutional_net_inflow=(ibuy - isell) * price / 10 if institutional_ok else None,
            per_capita_buy=buy_avg * price / 10 if buy_avg is not None else None,
            per_capita_sell=sell_avg * price / 10 if sell_avg is not None else None,
            buyer_power=power,
            buyer_seller_count_ratio=stock.real_buy_count / stock.real_sell_count if stock.real_sell_count else None,
            real_buy_share=stock.real_buy_volume / stock.total_volume if stock.total_volume > 0 else None,
            real_sell_share=stock.real_sell_volume / stock.total_volume if stock.total_volume > 0 else None,
            institutional_buy_share=ibuy / stock.total_volume if institutional_ok and stock.total_volume > 0 else None,
            institutional_sell_share=isell / stock.total_volume if institutional_ok and stock.total_volume > 0 else None,
            inflow_turnover_ratio=net_volume * price / turnover if turnover and turnover > 0 else None,
        )
        out["turnover_tomans"] = turnover / 10 if turnover is not None else None
        shares = getattr(stock, "shares_outstanding", None)
        free_float = getattr(stock, "free_float_shares", None)
        if shares is not None:
            if _number(shares, positive=True):
                out.update(market_cap_tomans=shares * price / 10,
                           inflow_market_cap_ratio=net_volume / shares, market_cap_status="ok")
            else:
                out["market_cap_status"] = "invalid"
        if free_float is not None:
            if (_number(free_float, positive=True)
                    and not (_number(shares, positive=True) and free_float > shares)):
                out.update(inflow_free_float_ratio=net_volume / free_float, free_float_status="ok")
            else:
                out["free_float_status"] = "invalid"
        trade_count = getattr(stock, "trade_count", None)
        if _count(trade_count) and trade_count > 0:
            out["average_trade_volume"] = stock.total_volume / trade_count
            out["average_trade_value"] = turnover / trade_count / 10 if turnover is not None else None
        nonfinite = [name for name, value in out.items()
                     if isinstance(value, float) and not math.isfinite(value)]
        if nonfinite:
            for name in nonfinite:
                out[name] = None
            out.update(status="invalid", errors=["nonfinite_result"], continuity_status="invalid_values")
            self._interrupt(code)
            self._interrupted.add(code)
            return out
        current = _Point(timestamp, stock.real_buy_volume, stock.real_sell_volume,
                         stock.total_volume, stock.real_buy_count, stock.real_sell_count,
                         turnover, power, price, ibuy if institutional_ok else None,
                         isell if institutional_ok else None, ibuy_count if institutional_ok else None,
                         isell_count if institutional_ok else None)
        continuity = "warming_up"
        if history:
            previous = history[-1]
            counter_pairs = [(current.buy, previous.buy), (current.sell, previous.sell),
                             (current.volume, previous.volume), (current.buy_count, previous.buy_count),
                             (current.sell_count, previous.sell_count), (current.turnover, previous.turnover),
                             (current.institutional_buy, previous.institutional_buy),
                             (current.institutional_sell, previous.institutional_sell),
                             (current.institutional_buy_count, previous.institutional_buy_count),
                             (current.institutional_sell_count, previous.institutional_sell_count)]
            if any(a is not None and b is not None and a < b for a, b in counter_pairs):
                history.clear()
                self._interrupt(code)
                continuity = "counter_reset"
            elif code in self._interrupted:
                self._interrupt(code)
                continuity = "interrupted"
            elif (timestamp - previous.at).total_seconds() > self.max_gap:
                self._interrupt(code)
                continuity = "gap"
            else:
                real_cycles, inst_cycles, first = self.streaks.get(code, (0, 0, None))
                increment = (current.buy - previous.buy) - (current.sell - previous.sell)
                if increment > 0:
                    first = previous.at if real_cycles == 0 else first
                    real_cycles += 1
                else:
                    real_cycles, first = 0, None
                if (current.institutional_buy is not None and previous.institutional_buy is not None
                        and current.institutional_sell is not None and previous.institutional_sell is not None):
                    inst_increment = ((current.institutional_buy - previous.institutional_buy)
                                      - (current.institutional_sell - previous.institutional_sell))
                    inst_cycles = inst_cycles + 1 if inst_increment > 0 else 0
                else:
                    inst_cycles = 0
                self.streaks[code] = (real_cycles, inst_cycles, first)
                continuity = "confirmed" if real_cycles >= self.cycles else "observing"
                out.update(positive_inflow_cycles=real_cycles, positive_institutional_cycles=inst_cycles,
                           sustained_inflow_seconds=(timestamp - first).total_seconds() if first else 0.0,
                           sustained_inflow=real_cycles >= self.cycles)
        if not history:
            self._interrupt(code)
        target = timestamp - timedelta(minutes=5)
        baseline = next((p for p in reversed(history) if p.at <= target), None)
        if baseline and (target - baseline.at).total_seconds() <= self.window_tolerance:
            if power is not None and baseline.power is not None:
                out["buyer_power_change_5m"] = power - baseline.power
                if baseline.power > 0:
                    out["buyer_power_growth_5m_percent"] = (power / baseline.power - 1) * 100
            out["price_return_5m_percent"] = (price / baseline.price - 1) * 100
            out["inflow_5m"] = ((current.buy - baseline.buy) - (current.sell - baseline.sell)) * price / 10
            if (current.institutional_buy is not None and baseline.institutional_buy is not None
                    and current.institutional_sell is not None and baseline.institutional_sell is not None):
                out["institutional_inflow_5m"] = ((current.institutional_buy - baseline.institutional_buy)
                                                - (current.institutional_sell - baseline.institutional_sell)) * price / 10
        # Ratios involving a tiny historical denominator can overflow too.
        nonfinite = [name for name, value in out.items()
                     if isinstance(value, float) and not math.isfinite(value)]
        if nonfinite:
            for name in nonfinite:
                out[name] = None
            out.update(status="invalid", errors=["nonfinite_result"], continuity_status="invalid_values",
                       positive_inflow_cycles=0, positive_institutional_cycles=0,
                       sustained_inflow=None, sustained_inflow_seconds=0.0)
            self._interrupt(code)
            self._interrupted.add(code)
            return out
        self._interrupted.discard(code)
        history.append(current)
        cutoff = timestamp - timedelta(seconds=300 + self.window_tolerance)
        while history and history[0].at < cutoff:
            history.popleft()
        out["continuity_status"] = continuity
        # Prune symbols absent longer than the useful rolling horizon.
        for old_code in list(self.history):
            if self.history[old_code] and self.history[old_code][-1].at < cutoff:
                del self.history[old_code]
                self.streaks.pop(old_code, None)
                self._interrupted.discard(old_code)
        return out
