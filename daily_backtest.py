"""Offline daily-only rule study. This is NOT the intraday 5/10-minute strategy."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, timedelta
import json
import math
from pathlib import Path
import tempfile

from config import Settings
from history import DailyClients, DailyPrice, HistoryStore


def study(prices, clients, settings, *, holding_sessions=5, buy_cost_bps=0,
          sell_cost_bps=0, slippage_bps=0, lookback=30, action_tolerance=.001,
          max_calendar_gap_days=7, signal_start=None, signal_end=None, evaluation_end=None):
    for value in (signal_start, signal_end, evaluation_end):
        if value is not None and not isinstance(value, date):
            raise ValueError("Study boundaries must be dates")
    if signal_start and signal_end and signal_start > signal_end:
        raise ValueError("Signal start must not exceed end")
    if signal_end and evaluation_end and evaluation_end < signal_end:
        raise ValueError("Evaluation boundary must cover the signal window")
    # Keep earlier sessions as warmup; never read prices after the evaluation
    # boundary to fill trades from a separate test period.
    prices = [p for p in prices if evaluation_end is None or date.fromisoformat(p.trading_date) <= evaluation_end]
    clients = [c for c in clients if evaluation_end is None or date.fromisoformat(c.trading_date) <= evaluation_end]
    if not isinstance(holding_sessions, int) or isinstance(holding_sessions, bool) or holding_sessions < 1:
        raise ValueError("holding_sessions must be a positive integer")
    if (not isinstance(lookback, int) or isinstance(lookback, bool) or lookback < 1
            or not isinstance(max_calendar_gap_days, int) or max_calendar_gap_days < 1):
        raise ValueError("Lookback and allowed calendar gap must be positive")
    for value in (buy_cost_bps, sell_cost_bps, slippage_bps):
        if not math.isfinite(value) or not 0 <= value < 10000:
            raise ValueError("Cost/slippage must be finite in [0,10000) basis points")
    if not prices:
        raise ValueError("No daily price history for this instrument")
    for row in prices:
        date.fromisoformat(row.trading_date)
        if any(isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) or x < 0
               for x in list(asdict(row).values())[2:]):
            raise ValueError("Invalid daily price values")
    if len({p.inscode for p in prices} | {c.inscode for c in clients}) != 1:
        raise ValueError("Study one instrument at a time")
    if len({p.trading_date for p in prices}) != len(prices) or len({c.trading_date for c in clients}) != len(clients):
        raise ValueError("Duplicate history dates")
    prices = sorted(prices, key=lambda p: p.trading_date)
    input_rows = len(prices)
    # Horizon counts sessions with observed trading in this instrument, not calendar days.
    prices = [p for p in prices if p.volume > 0 and p.trade_count > 0 and p.open_price > 0 and p.close_price > 0 and p.last_price > 0]
    by_date = {c.trading_date: c for c in clients}
    signals, trades, skipped = [], [], []
    exclusions = Counter()
    passes = Counter({key: 0 for key in ("buyer_power", "per_capita_buy", "volume_ratio", "positive_inflow", "all")})
    eligible_days = period_days = 0
    for i, price in enumerate(prices):
        day = date.fromisoformat(price.trading_date)
        if (signal_start and day < signal_start) or (signal_end and day > signal_end):
            continue
        period_days += 1
        if i < lookback:
            exclusions["insufficient_prior_sessions"] += 1
            continue
        # Unadjusted share counts/prices cannot be compared across reference
        # breaks. Warm up again instead of treating a capital action as a spike.
        if any(prices[j].previous_close <= 0 or abs(prices[j].previous_close / prices[j-1].close_price - 1) > action_tolerance
               for j in range(max(1, i-lookback+1), i+1)):
            exclusions["reference_break_in_lookback"] += 1
            continue
        client = by_date.get(price.trading_date)
        if client is None:
            exclusions["missing_client_data"] += 1
            continue
        numbers = list(asdict(client).values())[2:]
        if (any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0 for x in numbers)
                or any(not isinstance(x, int) or isinstance(x, bool) for x in (client.real_buy_count, client.real_sell_count,
                                                                                 client.institutional_buy_count, client.institutional_sell_count))):
            exclusions["invalid_client_values"] += 1
            continue
        tolerance = max(1, price.volume * 1e-6)
        if (abs(client.real_buy_volume + client.institutional_buy_volume - price.volume) > tolerance
                or abs(client.real_sell_volume + client.institutional_sell_volume - price.volume) > tolerance):
            exclusions["inconsistent_client_totals"] += 1
            continue
        if min(client.real_buy_count, client.real_sell_count, client.real_sell_volume) <= 0:
            exclusions["undefined_buyer_power"] += 1
            continue
        mean_volume = sum(p.volume for p in prices[i-lookback:i]) / lookback
        power = (client.real_buy_volume / client.real_buy_count) / (client.real_sell_volume / client.real_sell_count)
        per_capita = client.real_buy_volume * price.last_price / client.real_buy_count / 10
        ratio = price.volume / mean_volume
        net = (client.real_buy_volume - client.real_sell_volume) * price.last_price / 10
        eligible_days += 1
        conditions = {"buyer_power": power >= settings.buyer_power_min,
                      "per_capita_buy": per_capita >= settings.per_capita_min,
                      "volume_ratio": ratio >= settings.volume_ratio_min, "positive_inflow": net > 0}
        for key, passed in conditions.items():
            passes[key] += int(passed)
        passes["all"] += int(all(conditions.values()))
        if not all(conditions.values()):
            exclusions["daily_thresholds_not_met"] += 1
            continue
        signal = {"inscode": price.inscode, "date": price.trading_date, "buyer_power": power,
                  "per_capita_buy_tomans": per_capita, "volume_over_prior_sessions": ratio,
                  "estimated_net_inflow_tomans": net}
        signals.append(signal)
        entry_index, exit_index = i + 1, i + holding_sessions
        reason = None
        if exit_index >= len(prices):
            reason = "insufficient_future_sessions"
        else:
            # Do not interpret ex-rights/capital actions or unexplained discontinuities
            # as trading returns. We deliberately do not fabricate adjustment factors.
            for j in range(i + 1, exit_index + 1):
                prior, current = prices[j-1], prices[j]
                if (date.fromisoformat(current.trading_date) - date.fromisoformat(prior.trading_date)).days > max_calendar_gap_days:
                    reason = "long_halt_or_missing_history"
                    break
                if current.previous_close <= 0 or abs(current.previous_close / prior.close_price - 1) > action_tolerance:
                    reason = "corporate_action_or_reference_price_break"
                    break
        if reason:
            skipped.append({"signal_date": price.trading_date, "reason": reason})
            continue
        entry, exit_row = prices[entry_index], prices[exit_index]
        paid = entry.open_price * (1 + slippage_bps / 10000) * (1 + buy_cost_bps / 10000)
        received = exit_row.last_price * (1 - slippage_bps / 10000) * (1 - sell_cost_bps / 10000)
        trades.append({**signal, "entry_date": entry.trading_date, "exit_date": exit_row.trading_date,
                       "entry_open_rials": entry.open_price, "exit_last_rials": exit_row.last_price,
                       "exit_reference_close_rials": exit_row.close_price,
                       "gross_return_percent": (exit_row.last_price / entry.open_price - 1) * 100,
                       "net_return_percent": (received / paid - 1) * 100})
    returns = [t["net_return_percent"] for t in trades]
    return {"study": "daily_independent_event_returns_v2_NOT_intraday_strategy",
            "inscode": prices[0].inscode if prices else None, "observed_traded_sessions": len(prices),
            "input_price_rows": input_rows, "non_traded_price_rows_excluded": input_rows-len(prices),
            "matched_traded_client_days": sum(p.trading_date in by_date for p in prices),
            "signal_period_traded_sessions": period_days, "eligible_days_checked": eligible_days,
            "threshold_pass_days": dict(passes),
            "signal_start": signal_start.isoformat() if signal_start else None,
            "signal_end": signal_end.isoformat() if signal_end else None,
            "evaluation_end": evaluation_end.isoformat() if evaluation_end else None,
            "signals": len(signals), "evaluated": len(trades), "skipped_count": len(skipped),
            "excluded_days": dict(exclusions), "holding_traded_sessions": holding_sessions,
            "buy_cost_bps": buy_cost_bps, "sell_cost_bps": sell_cost_bps, "slippage_bps_per_side": slippage_bps,
            "mean_net_return_percent": sum(returns) / len(returns) if returns else None,
            "win_rate_percent": sum(r > 0 for r in returns) / len(returns) * 100 if returns else None,
            "rules": {"buyer_power_min": settings.buyer_power_min, "per_capita_min_tomans": settings.per_capita_min,
                      "volume_ratio_min": settings.volume_ratio_min, "volume_basis": f"prior_{lookback}_traded_sessions_excluding_signal_day",
                      "entry": "next_observed_traded_session_open", "exit": "Nth_traded_session_last_trade",
                      "net_real_inflow": "positive", "action_tolerance": action_tolerance,
                      "max_calendar_gap_days": max_calendar_gap_days},
            "limitations": ["Daily strategy: no sector ranking, base volume, 5/10m momentum or queue history.",
                            "Unadjusted prices: reference breaks crossing an event are excluded, not adjusted.",
                            "Daily first/last trades are hypothetical fills; queues/liquidity are not simulated.",
                            "pClosing is a TSE reference price, not used as an executable exit price.",
                            "Independent events can overlap; not portfolio return or drawdown.",
                            "Historical data may have later corrections; no point-in-time availability guarantee.",
                            "Manually chosen symbols can introduce selection/survivorship bias.",
                            "Zero cost inputs mean fees/taxes/slippage are omitted."],
            "trades": trades, "skipped": skipped}


def seed_demo(store):
    prices, clients = [], []
    at, previous = date(2025, 1, 4), 10000.
    for i in range(120):
        while at.weekday() not in {5, 6, 0, 1, 2}:
            at += timedelta(days=1)
        close = previous * (1 + .001 * math.sin(i / 4))
        volume = 10_000_000 if i in {40, 70, 100} else 1_000_000
        buy, sell = (.8 * volume, .1 * volume) if volume > 1_000_000 else (.6 * volume, .4 * volume)
        prices.append(DailyPrice("DEMO", at.isoformat(), previous * 1.0001,
                                 max(previous, close) * 1.01, min(previous, close) * .99,
                                 close, close, previous, volume, close * volume, 1000))
        clients.append(DailyClients("DEMO", at.isoformat(), buy, sell, 100, 200,
                                    volume-buy, volume-sell, 10, 10))
        previous = close
        at += timedelta(days=1)
    store.save(prices, clients, source="synthetic_demo")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("data/history.sqlite3"))
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--inscode")
    group.add_argument("--demo", action="store_true")
    parser.add_argument("--holding-sessions", type=int, default=5)
    parser.add_argument("--buy-cost-bps", type=float, default=0)
    parser.add_argument("--sell-cost-bps", type=float, default=0)
    parser.add_argument("--slippage-bps", type=float, default=0)
    parser.add_argument("--output", type=Path, default=Path("daily_report.json"))
    parser.add_argument("--signal-start", type=date.fromisoformat)
    parser.add_argument("--signal-end", type=date.fromisoformat)
    parser.add_argument("--evaluation-end", type=date.fromisoformat)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as temporary:
            if not args.demo and not args.database.is_file():
                raise ValueError("History database missing: download completed daily history first")
            store = HistoryStore(Path(temporary) / "daily_demo.sqlite3" if args.demo else args.database)
            try:
                if args.demo:
                    seed_demo(store)
                prices, clients, sources = store.load("DEMO" if args.demo else args.inscode)
            finally:
                store.close()  # Release SQLite handles before Windows temp cleanup.
            report = study(prices, clients, Settings.from_env(), holding_sessions=args.holding_sessions,
                           buy_cost_bps=args.buy_cost_bps, sell_cost_bps=args.sell_cost_bps,
                           slippage_bps=args.slippage_bps, signal_start=args.signal_start,
                           signal_end=args.signal_end, evaluation_end=args.evaluation_end)
        report["source"] = sources
        args.output.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key not in {"trades", "skipped", "limitations"}}, indent=2))
        print("Report:", args.output.resolve())
    except Exception as exc:
        parser.exit(2, f"Daily study failed ({type(exc).__name__}): {exc}\n")


if __name__ == "__main__":
    main()
