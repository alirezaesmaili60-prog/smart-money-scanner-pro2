"""Offline, hypothetical forward-return study of recorded signals; not fill simulation."""
from __future__ import annotations

import argparse
from contextlib import closing
from bisect import bisect_right, bisect_left
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile

from analyzer import Analyzer
from config import Settings, TEHRAN
from database import Database
from demo import demo_snapshot


def stamp(value):
    parsed = datetime.fromisoformat(str(value))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def evaluate(signals, observations, *, holding_minutes=10, max_gap_seconds=75,
             buy_cost_bps=0, sell_cost_bps=0, slippage_bps=0):
    """Next-observation entry and fixed-horizon exit; never use signal price as entry.

    Independent event returns can overlap. There is no capital allocation,
    portfolio equity curve, order-book fill guarantee, or parameter fitting.
    """
    for value in (holding_minutes, max_gap_seconds):
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Horizon and allowed gap must be finite and positive")
    for value in (buy_cost_bps, sell_cost_bps, slippage_bps):
        if not math.isfinite(value) or not 0 <= value < 10000:
            raise ValueError("Cost/slippage must be in [0,10000) basis points")
    groups = {}
    for row in observations:
        price = row.get("last_price")
        if price is None or not math.isfinite(price) or price <= 0:
            continue
        groups.setdefault(row["inscode"], []).append({**row, "at": stamp(row["timestamp"])})
    indexed = {}
    for code, rows in groups.items():
        rows.sort(key=lambda row: row["at"])
        if len({row["at"] for row in rows}) != len(rows):
            raise ValueError("Duplicate symbol/timestamp observations")
        indexed[code] = ([row["at"] for row in rows], rows)
    trades, skipped = [], []
    for signal in signals:
        at = stamp(signal["timestamp"])
        day = at.astimezone(TEHRAN).date()
        times, rows = indexed.get(signal["inscode"], ([], []))
        entry_index = bisect_right(times, at)
        reason = None
        if entry_index == len(rows):
            reason = "no_later_entry_observation"
        else:
            entry = rows[entry_index]
            if (entry["at"] - at).total_seconds() > max_gap_seconds:
                reason = "entry_data_gap"
            elif entry["at"].astimezone(TEHRAN).date() != day:
                reason = "entry_next_day"
        if reason is None:
            target = entry["at"] + timedelta(minutes=holding_minutes)
            exit_index = bisect_left(times, target)
            if exit_index == len(rows):
                reason = "no_exit_observation"
            else:
                exit_row = rows[exit_index]
                if (exit_row["at"] - target).total_seconds() > max_gap_seconds:
                    reason = "exit_data_gap"
                elif exit_row["at"].astimezone(TEHRAN).date() != day:
                    reason = "exit_next_day"
        if reason is None:
            if entry.get("quality") != "ok" or exit_row.get("quality") != "ok":
                reason = "unverified_observation"
            elif entry.get("queue_status") != "clear" or exit_row.get("queue_status") != "clear":
                reason = "queue_or_orderbook_unknown"
        if reason:
            skipped.append({"signal_id": signal.get("id"), "inscode": signal["inscode"], "reason": reason})
            continue
        entry_price = entry["last_price"] * (1 + slippage_bps / 10000)
        exit_price = exit_row["last_price"] * (1 - slippage_bps / 10000)
        gross = exit_row["last_price"] / entry["last_price"] - 1
        net = exit_price * (1 - sell_cost_bps / 10000) / (entry_price * (1 + buy_cost_bps / 10000)) - 1
        trades.append({"signal_id": signal.get("id"), "inscode": signal["inscode"],
                       "symbol": signal.get("symbol"), "signal_at": at.isoformat(),
                       "entry_at": entry["at"].isoformat(), "exit_at": exit_row["at"].isoformat(),
                       "entry_price_rials": entry_price, "exit_price_rials": exit_price,
                       "gross_return_percent": gross * 100, "net_return_percent": net * 100})
    returns = [trade["net_return_percent"] for trade in trades]
    return {"study": "hypothetical_independent_signal_forward_returns",
            "signals": len(signals), "evaluated": len(trades), "skipped_count": len(skipped),
            "holding_minutes": holding_minutes, "buy_cost_bps": buy_cost_bps,
            "sell_cost_bps": sell_cost_bps, "slippage_bps_per_side": slippage_bps,
            "win_rate_percent": sum(r > 0 for r in returns) / len(returns) * 100 if returns else None,
            "mean_net_return_percent": sum(returns) / len(returns) if returns else None,
            "trades": trades, "skipped": skipped,
            "limitations": ["Last-price observations are not guaranteed executable fills.",
                            "Overlapping signals are independent; no portfolio return or drawdown is inferred.",
                            "Zero cost parameters exclude actual brokerage fees, taxes and slippage.",
                            "Stored signals are evaluated; this does not rerun rules from raw historical snapshots."]}


def from_database(path, **kwargs):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError("Database does not exist; record market snapshots first")
    manifest = path.with_suffix(".manifest.json")
    if manifest.is_file() and json.loads(manifest.read_text(encoding="utf-8")).get("status") != "complete":
        raise ValueError("Replay was incomplete; this database cannot be evaluated")
    # sqlite3.Connection's context manager ends a transaction but does NOT
    # close the connection. Explicit closing also releases Windows file locks.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        signals = [dict(row) for row in connection.execute("SELECT * FROM buy_signals ORDER BY timestamp,id")]
        observations = [dict(row) for row in connection.execute("SELECT * FROM stock_metric_logs ORDER BY timestamp,id")]
    return evaluate(signals, observations, **kwargs)


def synthetic_database(path):
    settings = replace(Settings(), database_path=Path(path))
    database = Database(settings)
    analyzer = Analyzer(settings)
    origin = datetime(2026, 11, 2, 6, 0, tzinfo=timezone.utc)
    try:
        for tick in range(120):
            at = origin + timedelta(seconds=30 * tick)
            snapshot = demo_snapshot(at, tick)
            stocks = [replace(stock, last_price=stock.last_price * (1 + .002 * math.sin(tick / 10 + i)))
                      for i, stock in enumerate(snapshot.stocks)]
            database.persist(analyzer.analyze(replace(snapshot, stocks=stocks), now=at))
    finally:
        database.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--database", type=Path)
    source.add_argument("--demo", action="store_true")
    parser.add_argument("--holding-minutes", type=float, default=10)
    parser.add_argument("--buy-cost-bps", type=float, default=0)
    parser.add_argument("--sell-cost-bps", type=float, default=0)
    parser.add_argument("--slippage-bps", type=float, default=0)
    parser.add_argument("--output", type=Path, default=Path("backtest_report.json"))
    args = parser.parse_args()
    options = dict(holding_minutes=args.holding_minutes, buy_cost_bps=args.buy_cost_bps,
                   sell_cost_bps=args.sell_cost_bps, slippage_bps=args.slippage_bps)
    try:
        if args.demo:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "synthetic.db"
                synthetic_database(path)
                report = from_database(path, **options)
        else:
            report = from_database(args.database, **options)
        report["data_source"] = "SYNTHETIC_DEMO_NOT_MARKET_HISTORY" if args.demo else "user_local_recorded_signals"
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key not in {"trades", "skipped", "limitations"}}, indent=2))
        print("Report:", args.output.resolve())
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(2, f"Offline study failed: {exc}\n")


if __name__ == "__main__":
    main()
