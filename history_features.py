"""Completed-session level-one context from validated local official histories.

All money values are estimates in tomans using each session's last trade.
Today/future are excluded. Missing client days never disappear from a window.
"""
from datetime import date, timedelta
import math

from history import HistoryError, parse_clients, parse_prices

WINDOWS = (3, 5, 10, 20)
VOLUME_WINDOWS = (5, 20, 30, 60)


def _sanitize_context(result, *, calculation_error=False):
    """Never serialize nonfinite derived data or label it as confirmed."""
    bad = []
    def clean(value, path):
        if isinstance(value, float) and not math.isfinite(value):
            bad.append(path)
            return None
        if isinstance(value, dict):
            return {k: clean(v, f"{path}.{k}" if path else k) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v, f"{path}[{i}]") for i, v in enumerate(value)]
        return value
    result = clean(result, "")
    if bad or calculation_error or result.get("numeric_status") == "invalid":
        result.update(status="invalid", flow_status="invalid", numeric_status="invalid",
                      multiday_confirmation="unavailable")
        result["nonfinite_fields"] = sorted(set(result.get("nonfinite_fields", []) + bad))
        # Ratios/counts based on nonfinite derived buyer statistics cannot confirm demand.
        for key in ("buyer_power_above_2_days_10", "buyer_power_consecutive_above_2",
                    "buyer_power_5d_change", "per_capita_buy_5d_change_percent",
                    "per_capita_buy_increasing_sessions"):
            result[key] = None
        for count in WINDOWS:
            if result.get(f"net_real_inflow_{count}d") is None or result.get(f"net_institutional_inflow_{count}d") is None:
                if result.get("window_status", {}).get(f"flow_{count}") == "ready":
                    result["window_status"][f"flow_{count}"] = "invalid"
        for count in VOLUME_WINDOWS:
            if result.get(f"average_volume_{count}d") is None and result.get("window_status", {}).get(f"volume_{count}") == "ready":
                result["window_status"][f"volume_{count}"] = "invalid"
    else:
        result["numeric_status"] = "finite"
    return result


def _mean(values):
    values = list(values)
    count = len(values)
    if not count:
        return None
    try:
        ordinary = sum(values) / count
    except OverflowError:
        ordinary = float("inf")
    if math.isfinite(ordinary):
        return ordinary
    # An average can fit in float even when its intermediate sum does not.
    return sum(value / count for value in values)


def _continuous(prices, count):
    if len(prices) < count:
        return False, "insufficient"
    start = max(1, len(prices) - count)
    for i in range(start, len(prices)):
        previous, current = prices[i - 1], prices[i]
        if (date.fromisoformat(current.trading_date) - date.fromisoformat(previous.trading_date)).days > 10:
            return False, "history_gap"
        if previous.close_price <= 0 or current.previous_close <= 0 or abs(current.previous_close / previous.close_price - 1) > .001:
            return False, "reference_break"
    return True, "ready"


def _clients_valid(price, client):
    tolerance = max(1., price.volume * 1e-6)
    if (abs(client.real_buy_volume + client.institutional_buy_volume - price.volume) > tolerance
            or abs(client.real_sell_volume + client.institutional_sell_volume - price.volume) > tolerance):
        return False
    for volume, count in ((client.real_buy_volume, client.real_buy_count),
                          (client.real_sell_volume, client.real_sell_count),
                          (client.institutional_buy_volume, client.institutional_buy_count),
                          (client.institutional_sell_volume, client.institutional_sell_count)):
        if volume > 0 and count <= 0:
            return False
    return True


def _power(client):
    if min(client.real_buy_count, client.real_sell_count, client.real_sell_volume) <= 0:
        return None
    denominator = client.real_sell_volume / client.real_sell_count
    if denominator <= 0:
        return None  # possible float underflow is not infinite buyer power
    return (client.real_buy_volume / client.real_buy_count) / denominator


def _per_capita(price, client):
    if client.real_buy_count <= 0:
        return None
    return client.real_buy_volume * price.last_price / client.real_buy_count / 10


def _trailing_true(values):
    count = 0
    for value in reversed(values):
        if value is not True:
            break
        count += 1
    return count


def daily_features(price_payload, client_payload, inscode, day):
    """Return JSON-safe context for observed traded sessions strictly before day.

    Price comparisons and flow windows reject corporate reference breaks and
    long observation gaps; this is exclusion, not corporate-action adjustment.
    """
    rows = parse_prices(price_payload, inscode, start=day - timedelta(days=365), end=day - timedelta(days=1))
    prices = [p for p in rows if p.volume > 0 and p.trade_count > 0]
    last = prices[-1].trading_date if prices else None
    fresh = last is not None and (day - date.fromisoformat(last)).days <= 10
    result = {"version": "daily-level-one-v1", "source": "official_daily_api_unadjusted",
              "asof": day.isoformat(), "last_session": last, "price_sessions": len(prices),
              "matched_sessions": 0, "status": "partial", "price_status": "ready" if fresh else "stale" if prices else "insufficient",
              "flow_status": "unavailable", "window_status": {}, "client_status": "unavailable",
              "positive_real_days_10": None, "positive_institutional_days_10": None,
              "consecutive_institutional_buy_days": None, "buyer_power_above_2_days_10": None,
              "buyer_power_consecutive_above_2": None, "buyer_power_5d_change": None,
              "per_capita_buy_5d_change_percent": None, "per_capita_buy_increasing_sessions": None,
              "average_turnover_30d": None, "average_trade_count_30d": None,
              "price_change_5d_percent": None, "price_change_20d_percent": None,
              "multiday_confirmation": "unavailable"}
    for count in VOLUME_WINDOWS:
        ready, reason = _continuous(prices, count)
        result["average_volume_" + str(count) + "d"] = (_mean(p.volume for p in prices[-count:]) if ready and fresh else None)
        result["window_status"]["volume_" + str(count)] = reason if fresh else result["price_status"]
    ready30, _ = _continuous(prices, 30)
    if ready30 and fresh:
        result["average_turnover_30d"] = _mean(p.turnover_rials / 10 for p in prices[-30:])
        result["average_trade_count_30d"] = _mean(p.trade_count for p in prices[-30:])
    for count in (5, 20):
        ready, _ = _continuous(prices, count + 1)
        if ready and fresh and prices[-count - 1].close_price > 0:
            result[f"price_change_{count}d_percent"] = (prices[-1].close_price / prices[-count - 1].close_price - 1) * 100
    clients = {}
    if client_payload is not None:
        try:
            parsed = parse_clients(client_payload, inscode, start=day - timedelta(days=365), end=day - timedelta(days=1))
            clients = {c.trading_date: c for c in parsed}
            result["client_status"] = "ready"
        except (HistoryError, TypeError, ValueError):
            result["client_status"] = "invalid"
    valid = {p.trading_date: clients[p.trading_date] for p in prices
             if p.trading_date in clients and _clients_valid(p, clients[p.trading_date])}
    result["matched_sessions"] = len(valid)
    calculation_error = False
    for price in prices:
        client = valid.get(price.trading_date)
        if client is None:
            continue
        power, per_capita = _power(client), _per_capita(price, client)
        defined_power = min(client.real_buy_count, client.real_sell_count, client.real_sell_volume) > 0
        if ((defined_power and (power is None or not math.isfinite(power)))
                or (per_capita is not None and not math.isfinite(per_capita))):
            calculation_error = True
    valid_windows = {}
    for count in WINDOWS:
        continuous, reason = _continuous(prices, count)
        window = prices[-count:]
        complete = len(window) == count and all(p.trading_date in valid for p in window)
        ready = continuous and complete and fresh
        valid_windows[count] = ready
        result["window_status"]["flow_" + str(count)] = ("ready" if ready else result["price_status"] if not fresh else reason if not continuous else "missing_or_invalid_clients")
        real = sum((valid[p.trading_date].real_buy_volume - valid[p.trading_date].real_sell_volume) * p.last_price / 10 for p in window) if ready else None
        institutional = sum((valid[p.trading_date].institutional_buy_volume - valid[p.trading_date].institutional_sell_volume) * p.last_price / 10 for p in window) if ready else None
        result[f"net_real_inflow_{count}d"] = real
        result[f"net_institutional_inflow_{count}d"] = institutional
    if valid_windows[10]:
        recent = prices[-10:]
        real_signs = [valid[p.trading_date].real_buy_volume > valid[p.trading_date].real_sell_volume for p in recent]
        institutional_signs = [valid[p.trading_date].institutional_buy_volume > valid[p.trading_date].institutional_sell_volume for p in recent]
        powers = [_power(valid[p.trading_date]) for p in recent]
        result["positive_real_days_10"] = sum(real_signs)
        result["positive_institutional_days_10"] = sum(institutional_signs)
        if all(p is not None for p in powers):
            result["buyer_power_above_2_days_10"] = sum(p >= 2 for p in powers)
        # Trailing runs stop on missing, invalid or reference-discontinuous sessions.
        result["flow_status"] = "ready" if valid_windows[20] else "partial"
        result["multiday_confirmation"] = ("supported" if result["net_real_inflow_3d"] > 0 and result["net_real_inflow_5d"] > 0 and sum(real_signs) >= 6 else "mixed")
    elif any(valid_windows.values()):
        result["flow_status"] = "partial"
    else:
        result["flow_status"] = ("stale" if not fresh else "invalid" if result["client_status"] == "invalid" else "insufficient" if result["client_status"] == "ready" else "unavailable")
    trailing = []
    for index in range(len(prices) - 1, -1, -1):
        p = prices[index]
        if not fresh or p.trading_date not in valid:
            break
        if index < len(prices) - 1:
            ok, _ = _continuous(prices[index:], len(prices) - index)
            if not ok:
                break
        trailing.append((p, valid[p.trading_date]))
    trailing.reverse()
    if trailing:
        powers = [_power(c) for _, c in trailing]
        per_caps = [_per_capita(p, c) for p, c in trailing]
        result["consecutive_institutional_buy_days"] = _trailing_true([c.institutional_buy_volume > c.institutional_sell_volume for _, c in trailing])
        result["buyer_power_consecutive_above_2"] = _trailing_true([v is not None and v >= 2 for v in powers])
        result["per_capita_buy_increasing_sessions"] = _trailing_true([a is not None and b is not None and b > a for a, b in zip(per_caps, per_caps[1:])])
    if valid_windows[5]:
        first, last_price = prices[-5], prices[-1]
        first_client, last_client = valid[first.trading_date], valid[last_price.trading_date]
        bp0, bp1 = _power(first_client), _power(last_client)
        if bp0 is not None and bp1 is not None:
            result["buyer_power_5d_change"] = bp1 - bp0
        per0, per1 = _per_capita(first, first_client), _per_capita(last_price, last_client)
        if per0 is not None and per0 > 0 and per1 is not None:
            result["per_capita_buy_5d_change_percent"] = (per1 / per0 - 1) * 100
    result["status"] = "ready" if valid_windows[20] and result["average_volume_30d"] is not None else "partial" if fresh else result["price_status"]
    return _sanitize_context(result, calculation_error=calculation_error)


def with_live_ratios(context, stock):
    """Attach today's ratios without re-reading histories or using today's rows in means."""
    result = dict(context)
    if "window_status" in result:
        result["window_status"] = dict(result["window_status"])
    for count in VOLUME_WINDOWS:
        mean = result.get(f"average_volume_{count}d")
        volume = stock.total_volume
        result[f"relative_volume_{count}d"] = volume / mean if mean is not None and mean > 0 and math.isfinite(volume) and volume >= 0 else None
    for name, observed in (("turnover", stock.turnover_rials / 10 if stock.turnover_rials is not None else None),
                           ("trade_count", getattr(stock, "trade_count", None))):
        mean = result.get(f"average_{name}_30d")
        result[f"relative_{name}_30d"] = observed / mean if mean is not None and mean > 0 and observed is not None and math.isfinite(observed) and observed >= 0 else None
    return _sanitize_context(result)
