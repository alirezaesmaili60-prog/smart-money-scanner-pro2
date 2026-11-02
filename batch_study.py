"""Frozen multi-symbol daily study, with disjoint retrospective periods.

All market API requests must run on the user's LOCAL machine. No cloud fetches.
Historical comparisons are not represented as a genuinely unseen OOS test.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unicodedata

from filelock import FileLock

from config import ROOT, Settings, TEHRAN
from daily_backtest import seed_demo, study
from history import (HistoryClient, HistoryCooldown, HistoryError, HistoryStore,
                     cached_responses, parse_clients, parse_prices, save_response)

PRESET = [
    {"symbol": "فولاد", "group": "فلزات", "inscode": "46348559193224090"},
    {"symbol": "وبملت", "group": "بانک", "inscode": None},
    {"symbol": "شپنا", "group": "پالایش", "inscode": None},
    {"symbol": "جم", "group": "پتروشیمی", "inscode": None},
    {"symbol": "خودرو", "group": "خودرو", "inscode": None},
    {"symbol": "دسبحان", "group": "دارو", "inscode": None},
    {"symbol": "غزر", "group": "غذایی", "inscode": None},
    {"symbol": "رمپنا", "group": "تجهیزات", "inscode": None},
]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def new_protocol(today, costs):
    future_start = today + timedelta(days=1)
    settings = Settings()  # Fixed defaults: strategy environment overrides are not used.
    return {"schema_version": 1, "frozen_at": datetime.now(timezone.utc).isoformat(),
            "strategy_code_sha256": hashlib.sha256((ROOT / "daily_backtest.py").read_bytes()).hexdigest(),
            "universe": [dict(item) for item in PRESET],
            "selection": "Fixed illustrative cohort, chosen by category, not historical returns. Not market representative.",
            "group_labels": "Research categories, not independently verified historical TSE sector codes.",
            "rules": {"buyer_power_min": settings.buyer_power_min, "per_capita_min": settings.per_capita_min,
                      "volume_ratio_min": settings.volume_ratio_min},
            "study_options": {"holding_sessions": 5, "lookback": 30, "action_tolerance": .001,
                              "max_calendar_gap_days": 7, **costs},
            "periods": [
                {"name": "reference", "start": "2024-01-01", "end": "2024-12-31", "kind": "retrospective"},
                {"name": "comparison", "start": "2025-01-01", "end": (today-timedelta(days=1)).isoformat(),
                 "kind": "retrospective_already_partly_inspected"},
                {"name": "prospective", "start": future_start.isoformat(),
                 "end": (future_start+timedelta(days=89)).isoformat(), "kind": "prospective_plan_not_blindness_guarantee"},
            ],
            "prior_exposure": "Folad 2025-01-01 through 2026-11-01 was already inspected. Do not claim unseen OOS.",
            "parameter_search": "None. Rules, horizon, costs and cohort are frozen before acquisition."}


def ensure_protocol(folder, today, costs):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path, anchor = folder/"protocol.json", folder/"protocol.sha256"
    supplied = {key: value for key, value in costs.items() if value is not None}
    # Reuse the daily evaluator's parameter validation before any network activity.
    for value in supplied.values():
        if not math.isfinite(value) or not 0 <= value < 10000:
            raise ValueError("Costs must be finite basis points in [0,10000)")
    if path.exists():
        protocol = json.loads(path.read_text(encoding="utf-8"))
        if not anchor.is_file() or anchor.read_text().strip() != fingerprint(protocol):
            raise ValueError("Frozen protocol changed or its anchor is missing; choose a new --study-dir")
        if protocol["strategy_code_sha256"] != hashlib.sha256((ROOT/"daily_backtest.py").read_bytes()).hexdigest():
            raise ValueError("Strategy implementation changed; choose a new --study-dir for a new experiment")
        if any(protocol["study_options"].get(key) != value for key,value in supplied.items()):
            raise ValueError("Costs differ from frozen protocol; use a new --study-dir")
    else:
        if anchor.exists():
            raise ValueError("Protocol anchor exists without protocol; choose a new --study-dir")
        protocol = new_protocol(today, {key: value if value is not None else 0 for key,value in costs.items()})
        write_json(path, protocol)
        anchor.write_text(fingerprint(protocol), encoding="ascii")
    previous_end = None
    for period in protocol["periods"]:
        start, end = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
        if start > end or (previous_end and start <= previous_end):
            raise ValueError("Study periods must be nonempty and disjoint")
        previous_end = end
    return protocol


def normalize_symbol(value):
    return "".join(unicodedata.normalize("NFKC", value).replace("ي","ی").replace("ك","ک").replace("\u200c","").split())


async def resolve(item, client, saved):
    if item["inscode"]:
        return item["inscode"]
    existing = saved.get(item["symbol"])
    if existing:
        if not isinstance(existing, str) or not existing.isdigit():
            raise HistoryError("Invalid saved instrument resolution")
        return existing
    if client is None:
        raise HistoryError("No saved instrument ID; run --download --ack-local once")
    matches = await client.search(item["symbol"])
    exact = {row["inscode"] for row in matches if normalize_symbol(row["symbol"]) == normalize_symbol(item["symbol"])}
    if len(exact) != 1:
        raise HistoryError("Exact symbol did not resolve uniquely; no arbitrary first match selected")
    return exact.pop()


def evaluate_periods(prices, clients, protocol, today):
    settings = replace(Settings(), **protocol["rules"])
    result = {}
    for period in protocol["periods"]:
        start, end = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
        if start >= today:
            result[period["name"]] = {"status": "not_started", "report": None}
            continue
        boundary = min(end, today-timedelta(days=1))
        if not any(start <= date.fromisoformat(p.trading_date) <= boundary and p.volume > 0 for p in prices):
            result[period["name"]] = {"status": "no_traded_history_in_period", "report": None}
            continue
        report = study(prices, clients, settings, signal_start=start, signal_end=boundary,
                       evaluation_end=boundary, **protocol["study_options"])
        status = "observed" if report["eligible_days_checked"] else "no_eligible_sessions"
        if today <= end:
            status = "collecting" if status == "observed" else status
        result[period["name"]] = {"status": status, "report": report}
    return result


def aggregate(symbols, protocol, today):
    summaries = {}
    for period in protocol["periods"]:
        reports, events, passed, exclusions = [], [], Counter(), Counter()
        statuses = []
        for symbol in symbols:
            data = symbol.get("periods", {}).get(period["name"], {"status": symbol["status"], "report": None})
            statuses.append({"symbol": symbol["symbol"], "status": data["status"]})
            report = data["report"]
            if report is None:
                continue
            reports.append(report)
            events.extend(report["trades"])
            passed.update(report["threshold_pass_days"])
            exclusions.update(report["excluded_days"])
        returns = [event["net_return_percent"] for event in events]
        means = [r["mean_net_return_percent"] for r in reports if r["evaluated"]]
        if date.fromisoformat(period["start"]) >= today:
            status="not_started"
        elif date.fromisoformat(period["end"]) >= today:
            status="collecting"
        else:
            status="cohort_evaluated" if all(item["status"]=="observed" for item in statuses) else "partial"
        summaries[period["name"]] = {
            "status": status,
            **period, "symbols_expected": len(symbols), "symbol_statuses": statuses,
            "symbols_with_observations": len(reports), "symbols_with_evaluated_events": len(means),
            "eligible_days_checked": sum(r["eligible_days_checked"] for r in reports),
            "threshold_pass_days": dict(passed), "excluded_days": dict(exclusions),
            "signals": sum(r["signals"] for r in reports), "evaluated": len(events),
            "skipped_count": sum(r["skipped_count"] for r in reports),
            "event_weighted_mean_net_return_percent": sum(returns)/len(returns) if returns else None,
            "equal_symbol_mean_net_return_percent": sum(means)/len(means) if means else None,
            "win_rate_percent": sum(r>0 for r in returns)/len(returns)*100 if returns else None,
            "warning": "Independent overlapping event returns, not portfolio returns or statistical proof. Zero-trade symbols are not zero-profit samples.",
        }
    return summaries


async def run_batch(args, *, today=None, transport=None):
    today = today or datetime.now(TEHRAN).date()
    folder = Path(args.study_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with FileLock(str(folder/"batch.lock"), timeout=0):
        costs = {key: getattr(args,key,None) for key in ("buy_cost_bps","sell_cost_bps","slippage_bps")}
        protocol = ensure_protocol(folder, today, costs)  # Frozen before search or market data.
        protocol_sha = fingerprint(protocol)
        resolutions_path = folder/"resolutions.json"
        if resolutions_path.exists():
            resolution_document = json.loads(resolutions_path.read_text(encoding="utf-8"))
            if resolution_document["protocol_sha256"] != protocol_sha:
                raise ValueError("Resolution file belongs to another protocol")
            resolutions = resolution_document["instruments"]
        else:
            resolutions = {}
        client = HistoryClient(Settings.from_env(), transport=transport) if args.download else None
        store = None
        symbols, cooldown = [], None
        used_codes = set()
        start = date.fromisoformat(protocol["periods"][0]["start"]) - timedelta(days=180)
        end = min(today-timedelta(days=1),date.fromisoformat(protocol["periods"][-1]["end"]))
        try:
            if not args.download and not Path(args.database).is_file():
                # --from-cache imports saved response pairs into a fresh cache if needed.
                Path(args.database).parent.mkdir(parents=True, exist_ok=True)
            store = HistoryStore(args.database)
            for index, item in enumerate(protocol["universe"],1):
                entry = {"symbol":item["symbol"],"group":item["group"],"inscode":None,"status":"pending"}
                print(f"[{index}/{len(protocol['universe'])}] Resolving/acquiring instrument...", flush=True)
                if cooldown:
                    entry.update(status="blocked_by_cooldown",error=cooldown)
                    symbols.append(entry)
                    continue
                try:
                    code = await resolve(item,client,resolutions)
                    if code in used_codes:
                        raise HistoryError("Two cohort symbols resolved to the same instrument; duplicate rejected")
                    used_codes.add(code)
                    entry["inscode"] = code
                    resolutions[item["symbol"]] = code
                    write_json(resolutions_path,{"protocol_sha256":protocol_sha,"instruments":resolutions})
                    if args.download:
                        await asyncio.sleep(.5)
                        prices_payload,clients_payload = await client.download(code)
                        save_response(args.raw_dir,code,"prices",prices_payload)
                        save_response(args.raw_dir,code,"clients",clients_payload)
                        fetched_at = datetime.now(timezone.utc)
                    else:
                        prices_payload,clients_payload,fetched_at = cached_responses(args.raw_dir,code)
                    prices = parse_prices(prices_payload,code,start=start,end=end)
                    clients = parse_clients(clients_payload,code,start=start,end=end)
                    if not prices:
                        raise HistoryError("No completed price data in study range")
                    store.save(prices,clients,fetched_at=fetched_at)
                    # Use exactly this acquisition; unrelated existing cache rows cannot leak in.
                    traded = {p.trading_date for p in prices if p.volume>0 and p.trade_count>0}
                    client_dates = {c.trading_date for c in clients}
                    entry.update(status="acquired",data_source="tsetmc_daily_api",fetched_at=fetched_at.isoformat(),
                                 data_sha256=fingerprint({"prices":[asdict(p) for p in prices],"clients":[asdict(c) for c in clients]}),
                                 coverage={"traded_price_days":len(traded),"matched_traded_days":len(traded&client_dates),
                                           "traded_days_missing_clients":sorted(traded-client_dates)},
                                 periods=evaluate_periods(prices,clients,protocol,today))
                except HistoryCooldown as exc:
                    cooldown = str(exc)
                    entry.update(status="error",error=cooldown)
                except Exception as exc:
                    # No request exception URLs or credentials are emitted here.
                    detail = str(exc) if isinstance(exc,(HistoryError,ValueError)) else type(exc).__name__
                    entry.update(status="error",error=detail)
                symbols.append(entry)
                write_json(folder/"progress.json",{"protocol_sha256":protocol_sha,"completed":index,"symbols":symbols})
        finally:
            if client:
                await client.close()
            if store:
                store.close()
        return build_report(symbols,protocol,today,"tsetmc_daily_api")


def build_report(symbols, protocol, today, source):
    historical_names = [p["name"] for p in protocol["periods"] if p["kind"].startswith("retrospective")]
    incomplete = any(s["status"] != "acquired" or any(s.get("periods",{}).get(name,{}).get("status") != "observed"
                                                          for name in historical_names) for s in symbols)
    return {"status":"partial" if incomplete else "completed_retrospective_comparison", "source":source,
            "as_of":today.isoformat(),"generated_at":datetime.now(timezone.utc).isoformat(),
            "protocol_sha256":fingerprint(protocol),"protocol":protocol,
            "failed_symbols":sum(s["status"]!="acquired" for s in symbols),
            "summaries":aggregate(symbols,protocol,today),"symbols":symbols,
            "limitations":["Daily-only strategy; not the intraday sector/5m/10m strategy.",
                           "Historical windows are disjoint retrospective comparisons, not genuinely unseen OOS.",
                           "Prospective period is a plan; a local protocol cannot prove no peeking or trusted timestamps.",
                           "Current manually selected cohort introduces selection/survivorship bias; categories are illustrative.",
                           "Returns are descriptive independent events, not portfolio performance; queues/liquidity not simulated.",
                           "Zero cost inputs exclude actual fees/taxes/slippage. Historical corrections may change later data.",
                           "Period boundaries censor trades without a full holding horizon inside that period.",
                           "Observed coverage is not certified against a complete exchange calendar."]}


def run_demo(folder, today, costs):
    protocol = ensure_protocol(folder,today,costs)
    store = HistoryStore(Path(folder)/"demo.sqlite3")
    try:
        seed_demo(store)
        prices,clients,_ = store.load("DEMO")
    finally:
        store.close()
    symbols=[]
    for index,item in enumerate(protocol["universe"],1):
        code=f"DEMO{index}"
        p, c = [], []
        for shift in (timedelta(days=-364),timedelta(0)):
            p.extend(replace(row,inscode=code,trading_date=(date.fromisoformat(row.trading_date)+shift).isoformat()) for row in prices)
            c.extend(replace(row,inscode=code,trading_date=(date.fromisoformat(row.trading_date)+shift).isoformat()) for row in clients)
        symbols.append({"symbol":f"DEMO-{index}","group":item["group"],"inscode":code,"status":"acquired",
                        "data_source":"synthetic_demo","periods":evaluate_periods(p,c,protocol,today)})
    return build_report(symbols,protocol,today,"SYNTHETIC_DEMO_NOT_MARKET_HISTORY")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download",action="store_true")
    mode.add_argument("--from-cache",action="store_true")
    mode.add_argument("--demo",action="store_true")
    parser.add_argument("--ack-local",action="store_true")
    parser.add_argument("--study-dir",type=Path,default=ROOT/"data"/"batch_study")
    parser.add_argument("--database",type=Path,default=ROOT/"data"/"history.sqlite3")
    parser.add_argument("--raw-dir",type=Path,default=ROOT/"data"/"history_raw")
    parser.add_argument("--output",type=Path)
    for name in ("buy-cost-bps","sell-cost-bps","slippage-bps"):
        parser.add_argument("--"+name,type=float)
    args=parser.parse_args()
    if args.download and not args.ack_local:
        parser.error("--download requires --ack-local; market requests run on your LOCAL machine only")
    try:
        if args.demo:
            with tempfile.TemporaryDirectory() as temporary:
                report=run_demo(Path(temporary),datetime.now(TEHRAN).date(),
                                {key:getattr(args,key) for key in ("buy_cost_bps","sell_cost_bps","slippage_bps")})
        else:
            report=asyncio.run(run_batch(args))
        output=args.output or ROOT/("batch_demo_report.json" if args.demo else "batch_report.json")
        write_json(output,report)
        print("Status:",report["status"],"Failed symbols:",report["failed_symbols"])
        for name,summary in report["summaries"].items():
            print(name,"status:",summary["status"],"signals:",summary["signals"],"evaluated:",summary["evaluated"])
        print("Report:",output.resolve())
        return 1 if report["status"]=="partial" else 0
    except Exception as exc:
        print("Batch study failed:",type(exc).__name__,str(exc))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
