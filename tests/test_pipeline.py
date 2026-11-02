"""Direct-source contracts joined end-to-end with HTTP mocks; never live polling."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import httpx

from analyzer import Analyzer
from config import Settings
from database import Database
from enrichment import OfficialEnricher
from fetcher import TSEFetcher


def test_legacy_json_enrichment_analysis_and_signal_persistence(tmp_path):
    now = [datetime(2026, 11, 2, 6, 30, tzinfo=timezone.utc)]
    iteration = [0]
    calls = []
    settings = replace(Settings(), database_path=tmp_path / "pipeline.db")

    def handle(request):
        calls.append(request.url.host)
        tick = iteration[0]
        volume = 24_000_000 + tick * 3_000_000
        if "MarketWatchPlus" in request.url.path:
            row = ",".join(["123", "IRO1SYNTH001", "نمونه", "Synthetic only",
                            "100000" if tick == 0 else "100500", "10000", "10000", "10000",
                            "100", str(volume), str(volume * 10000), "9900", "10100", "10000",
                            "0", "1000000", "0", "0", "27", "10300", "9700", "100000000", "300"])
            return httpx.Response(200, text="@@" + row + ";@123,1,1,1,10000,10001,100000,100000;")
        if "ClientTypeAll" in request.url.path:
            buy = 20_000_000 + tick * 2_000_000
            sell = 5_000_000 + tick * 500_000
            return httpx.Response(200, text=f"123,100,10,{buy},1000000,200,10,{sell},1000000;")
        assert request.url.path.endswith("GetInstrumentInfo/123")
        return httpx.Response(200, json={"instrumentInfo": {
            "insCode": 123, "lVal18AFC": "نمونه", "yVal": 300,
            "instrumentState": {"cEtaval": "A", "dEven": 20261102, "hEven": 90000},
            "sector": {"lSecVal": "صنعت مصنوعی"},
        }})

    async def run():
        transport = httpx.MockTransport(handle)
        fetcher = TSEFetcher(settings, transport=transport, clock=lambda: now[0])
        enricher = OfficialEnricher(settings, transport=transport, clock=lambda: now[0])
        database = Database(settings)
        analyzer = Analyzer(settings)
        try:
            initial = await enricher.enrich(await fetcher.fetch())
            assert initial.stocks[0].trading_status == "active"
            assert not analyzer.analyze(initial, now=now[0]).stocks[0].eligible
            now[0] += timedelta(minutes=5)
            iteration[0] = 1
            current = await enricher.enrich(await fetcher.fetch())
            analysis = analyzer.analyze(current, now=now[0])
            assert analysis.stocks[0].eligible
            assert analysis.stocks[0].inflow_5m == 1_500_000_000
            assert len(database.persist(analysis)) == 1
            assert not database.persist(analysis)
            assert len(database.read_table("buy_signals")) == 1
            assert set(calls) == {"old.tsetmc.com", "cdn.tsetmc.com"}
        finally:
            await fetcher.close()
            await enricher.close()
            database.close()

    asyncio.run(run())
