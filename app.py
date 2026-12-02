"""Engine entry point; local and explicitly selected public-cloud execution."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone, time as clock_time
import json
import logging
import os
from pathlib import Path
import signal
import sys
import time

from filelock import FileLock, Timeout

from alert import TelegramDispatcher
from volume_history import VolumeHistory
from intraday_volume import IntradayVolume
from analyzer import Analyzer
from config import ROOT, Settings, TEHRAN
from database import Database
from demo import demo_snapshot
from enrichment import OfficialEnricher
from fetcher import TSEFetcher
from recording import append_snapshot
from source_clock import snapshot_business_time
from opportunities import assess_batch, VERSION as OPPORTUNITY_VERSION
from opportunity_store import OpportunityStore

log = logging.getLogger("tse_engine")
UTC = timezone.utc


def write_status(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def load_metadata(path: Path | None) -> dict:
    """Optional, reviewed static classification, never a fabricated live status."""
    if path is None:
        return {}
    content = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(content, dict):
        raise ValueError("Metadata must be a JSON object keyed by inscode")
    for key, entry in content.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            raise ValueError("Invalid instrument metadata")
        if set(entry) - {"instrument_type", "sector_name"} or any(not isinstance(v, str) for v in entry.values()):
            raise ValueError("Metadata permits only instrument_type and sector_name strings")
    return content


async def run_engine(settings: Settings, *, demo: bool, cycles: int | None = None,
                     stop: asyncio.Event | None = None, public_cloud: bool = False) -> dict:
    """Run until shutdown or a finite cycle budget; no remote access in demo."""
    stop = stop or asyncio.Event()
    lock = FileLock(str(settings.database_path) + ".engine.lock")
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    with lock.acquire(timeout=0):
        db = Database(settings)
        fetcher = None
        dispatcher = None
        enricher = None
        volume_history = None
        intraday_volume = None
        opportunities = None
        opportunity_dispatcher = None
        state = {"state": "starting", "source": "demo" if demo else "live",
                 "database_path": str(settings.database_path.resolve()), "engine_pid":os.getpid(), "last_success": None,
                 "last_snapshot": None, "last_poll": None, "warming_up": True,
                 "error": None, "signals": 0,"history_enabled":settings.volume_history_enabled and not demo}
        try:
            metadata = load_metadata(settings.metadata_path)
            analyzer = Analyzer(settings)
            intraday_volume = IntradayVolume(settings, retention_days=45 if public_cloud else 180)
            # Demo cannot send Telegram messages even if credentials are configured.
            alert_settings = replace(settings, telegram_token="", telegram_chat_id="", telegram_proxy=None) if demo else settings
            legacy_alert_settings=(replace(alert_settings,telegram_token='',telegram_chat_id='',telegram_proxy=None)
                                   if settings.opportunity_engine_enabled else alert_settings)
            dispatcher = TelegramDispatcher(legacy_alert_settings, db)
            await dispatcher.start()
            if settings.opportunity_engine_enabled:
                opportunities=OpportunityStore(settings)
                opportunity_dispatcher=TelegramDispatcher(alert_settings,opportunities)
                await opportunity_dispatcher.start()
                state['opportunity_version']=OPPORTUNITY_VERSION
            if demo:
                origin = datetime.now(UTC)
                # Historical synthetic replay seeds windows without writing fictitious
                # history into the database or waiting ten real minutes.
                for tick in range(21):
                    at = origin - timedelta(seconds=(21 - tick) * 30)
                    analyzer.analyze(demo_snapshot(at, tick), now=at)
            else:
                fetcher = TSEFetcher(settings)
                if settings.volume_history_enabled:
                    volume_history = VolumeHistory(settings)
                    volume_history.start()
                if settings.enrichment_enabled:
                    enricher = OfficialEnricher(settings)
            count = 0
            cleaned_day = None
            write_status(settings.status_path, state)
            while not stop.is_set() and (cycles is None or count < cycles):
                started = time.monotonic()
                now = datetime.now(UTC)
                state["last_poll"] = now.isoformat()
                in_session = demo or settings.in_trading_session(now)
                try:
                    local_clock=now.astimezone(TEHRAN).time().replace(tzinfo=None)
                    db.expire_signal_states(now,close_session=not demo and local_clock>=clock_time.fromisoformat(settings.market_close))
                    dispatcher._refill()
                    if not in_session:
                        state.update(state="outside_hours", error=None)
                        if opportunities:
                            opportunities.tick(now,source=state['source'],close_session=local_clock>=clock_time.fromisoformat(settings.market_close))
                            opportunity_dispatcher._refill()
                    else:
                        snapshot = demo_snapshot(now, 21 + count) if demo else await fetcher.fetch()
                        if metadata and not demo:
                            snapshot = replace(snapshot, stocks=[replace(stock, **metadata.get(stock.inscode, {})) for stock in snapshot.stocks])
                        if enricher:
                            if opportunities:enricher.prioritize(opportunities.priority_codes(now))
                            snapshot = await enricher.enrich(snapshot)
                            state["enrichment_errors"] = enricher.error_count
                        state["matched_stocks"] = len(snapshot.stocks)
                        state["classified_stocks"] = sum(s.instrument_type in {"equity", "stock", "common_stock"} for s in snapshot.stocks)
                        state["verified_active_stocks"] = sum((s.trading_status or "").lower() in {"a", "active", "trading"} for s in snapshot.stocks)
                        if volume_history:
                            snapshot = volume_history.apply(snapshot)
                        snapshot = intraday_volume.apply(snapshot)
                        analysis_at = datetime.now(UTC)
                        if settings.recording_enabled:
                            state["recording_file"] = str(append_snapshot(settings.recording_path, snapshot, recorded_at=analysis_at))
                        result = analyzer.analyze(snapshot, now=analysis_at)
                        # A slow acquisition can cross the configured close boundary.
                        guard_now=datetime.now(UTC)
                        business_guard=snapshot_business_time(snapshot,guard_now)
                        guard_closed=(not demo and any(t.astimezone(TEHRAN).time().replace(tzinfo=None)>=clock_time.fromisoformat(settings.market_close)
                                                      for t in (guard_now,business_guard)))
                        if not demo and (not settings.in_trading_session(guard_now)
                                         or not settings.in_trading_session(business_guard)):
                            for metric in result.stocks:
                                metric.eligible = False
                                metric.reason += ";outside_trading_session"
                                metric.level_one_confirmation = "invalid"
                                metric.level_one_reasons += ";outside_trading_session"
                                if metric.entry_quality_json:
                                    entry=json.loads(metric.entry_quality_json)
                                    entry.update(status="blocked",entry_score=None,limits_passed=None,
                                                 reasons=list(entry.get("reasons",[]))+["outside_trading_session"])
                                    metric.entry_quality_json=json.dumps(entry,ensure_ascii=False,allow_nan=False)
                        if not demo and guard_closed:
                            for metric in result.stocks:
                                if metric.accumulation_json:
                                    pattern=json.loads(metric.accumulation_json)
                                    pattern.update(status="blocked",reasons=list(pattern.get("reasons",[]))+["outside_trading_session"])
                                    metric.accumulation_json=json.dumps(pattern,ensure_ascii=False,allow_nan=False)
                        # The public view only reads opportunities. Do not copy
                        # every full-market raw row into the free host's disk.
                        created = [] if public_cloud else db.persist(result,source=state["source"],assessment_at=datetime.now(UTC))
                        for candidate in created:
                            dispatcher.enqueue(candidate)
                        if opportunities:
                            assessment=assess_batch(result,settings,source=state['source'],now=guard_now)
                            opportunities.persist(assessment)
                            state['opportunity_funnel']=assessment['counts']
                            state['opportunity_missing_optional']=assessment['missing_optional']
                            opportunity_dispatcher._refill()
                        if guard_closed:
                            db.expire_signal_states(guard_now,close_session=True)
                            if opportunities:opportunities.tick(guard_now,source=state['source'],close_session=True)
                        # Events have a separate durable outbox; refill never blocks polling.
                        dispatcher._refill()
                        state.update(state="running", last_success=datetime.now(UTC).isoformat(),
                                     last_snapshot=snapshot.timestamp.isoformat(),
                                     warming_up=result.warming_up, error=None,
                                     signals=state["signals"] + len(created),
                                     window_ready_stocks=sum(s.inflow_5m is not None and s.inflow_10m is not None for s in result.stocks),
                                     initial_candidates=sum(s.eligible for s in result.stocks),
                                     level_one_confirmed_stocks=sum(s.level_one_confirmation=='confirmed' for s in result.stocks))
                        log.info("%s: %d stocks, %d sectors, %d new candidates",
                                 state["source"], len(result.stocks), len(result.sectors), len(created))
                    day = now.date()
                    if day != cleaned_day:
                        db.cleanup(now)
                        if opportunities:opportunities.cleanup(now)
                        cleaned_day = day
                except Exception as exc:
                    # Arbitrary network exception messages can contain URLs/secrets.
                    # Type is diagnostic; fixed public fetch errors are safe to expose.
                    from fetcher import FetchError
                    detail = str(exc) if isinstance(exc, FetchError) else type(exc).__name__
                    state.update(state="error", error=detail)
                    # A failed fetch is data unavailability, never evidence of selling.
                    db.expire_signal_states(datetime.now(UTC))
                    if opportunities:opportunities.tick(datetime.now(UTC),source=state['source'])
                    dispatcher._refill()
                    log.error("Polling cycle failed: %s", detail)
                write_status(settings.status_path, state)
                count += 1
                if cycles is not None and count >= cycles:
                    break
                interval = settings.poll_interval_seconds if in_session else settings.outside_hours_interval_seconds
                try:
                    await asyncio.wait_for(stop.wait(), timeout=max(0.001, interval - (time.monotonic() - started)))
                except asyncio.TimeoutError:
                    pass
        finally:
            if intraday_volume:
                intraday_volume.close()
            if volume_history:
                await volume_history.close()
            if fetcher:
                await fetcher.close()
            if enricher:
                await enricher.close()
            if dispatcher:
                await dispatcher.close()
            if opportunity_dispatcher:
                await opportunity_dispatcher.close()
            if opportunities:opportunities.close()
            db.close()
            state["state"] = "stopped" if state["state"] != "error" else "error"
            write_status(settings.status_path, state)
        return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="Synthetic offline market (default)")
    mode.add_argument("--live", action="store_true", help="Direct TSETMC polling on your LOCAL machine only")
    parser.add_argument("--ack-local", action="store_true", help="Confirm --live is running on your own local machine")
    parser.add_argument("--cycles", type=int, help="Stop after N cycles")
    parser.add_argument("--interval", type=float, help="Polling interval in seconds")
    parser.add_argument("--clock-source",choices=["local","provider"],help="Explicit source timestamp reference; OS clock is never changed")
    args = parser.parse_args(argv)
    if args.live and not args.ack_local:
        parser.error("--live requires --ack-local; use cloud_app.py for the separate cloud deployment")
    if args.cycles is not None and args.cycles <= 0:
        parser.error("--cycles must be positive")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
        if args.clock_source:
            settings=replace(settings,clock_source=args.clock_source)
        if not args.live and "TSE_DATABASE_PATH" not in os.environ:
            settings = replace(settings, database_path=ROOT / "tse_smart_money_demo.db")
        if args.interval is not None:
            settings = replace(settings, poll_interval_seconds=args.interval)

        async def launch():
            stop = asyncio.Event()
            loop = asyncio.get_running_loop()
            if os.name=="nt" and hasattr(signal,"SIGBREAK"):
                signal.signal(signal.SIGBREAK,lambda *_:loop.call_soon_threadsafe(stop.set))
            for event in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(event, stop.set)
                except NotImplementedError:  # Windows default event loop
                    pass
            return await run_engine(settings, demo=not args.live, cycles=args.cycles, stop=stop)

        result = asyncio.run(launch())
        return 1 if result["state"] == "error" else 0
    except Timeout:
        log.error("Another engine already owns this database")
        return 2
    except (ValueError, OSError) as exc:
        log.error("Local setup failed (%s); check configuration and writable paths", type(exc).__name__)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
