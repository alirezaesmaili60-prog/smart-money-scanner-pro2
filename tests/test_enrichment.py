"""Synthetic JSON contract tests only; no official endpoints are contacted."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from domain import MarketSnapshot, StockSnapshot
from enrichment import EnrichmentError, OfficialEnricher, parse_instrument_info

NOW = datetime(2026, 11, 2, 6, 30, tzinfo=timezone.utc)


def stock(code="123"):
    return StockSnapshot(inscode=code, symbol="نمونه", sector_code="27", sector_name="27",
                         last_price=100000, previous_close=100000, total_volume=1_000_000,
                         base_volume=100000, real_buy_volume=800000, real_buy_count=10,
                         real_sell_volume=200000, real_sell_count=20)


def snapshot(stocks=None):
    return MarketSnapshot(NOW, stocks or [stock()], NOW, NOW, "live")


def settings(**changes):
    result = dict(timeout_seconds=1, retry_attempts=1, backoff_seconds=.01,
                  max_data_age_seconds=90, max_source_skew_seconds=15,
                  enrichment_cache_seconds=30, enrichment_enabled=True,
                  enrichment_max_per_cycle=5, enrichment_concurrency=2,
                  buyer_power_min=2, per_capita_min=50_000_000, volume_ratio_min=1.8,
                  price_change_min=-2, price_change_max=3)
    result.update(changes)
    return SimpleNamespace(**result)


def payload(code="123", yval=300, state="A"):
    return {"instrumentInfo": {"insCode": int(code), "lVal18AFC": "نمونه",
                               "lSoc30": "Company name, not sector", "yVal": yval,
                               "instrumentState": {"cEtaval": state, "dEven": 20261031, "hEven": 90000}}}


def test_supported_metadata_old_state_change_remains_valid():
    metadata = parse_instrument_info(payload(), stock(), NOW)
    assert metadata.instrument_type == "equity"
    assert metadata.trading_status == "active"
    assert metadata.state_changed_at < NOW - timedelta(days=1)
    assert metadata.sector_name is None


@pytest.mark.parametrize("change", [
    lambda p: p["instrumentInfo"].pop("instrumentState"),
    lambda p: p["instrumentInfo"].pop("yVal"),
    lambda p: p["instrumentInfo"].update(yVal=True),
    lambda p: p["instrumentInfo"].update(insCode=456),
    lambda p: p["instrumentInfo"].update(lVal18AFC="دیگر"),
    lambda p: p["instrumentInfo"]["instrumentState"].pop("hEven"),
    lambda p: p["instrumentInfo"]["instrumentState"].update(dEven=20261340),
    lambda p: p["instrumentInfo"]["instrumentState"].update(dEven=20261103),
    lambda p: p["instrumentInfo"]["instrumentState"].update(cEtaval=""),
])
def test_missing_ambiguous_or_future_metadata_fails_closed(change):
    data = payload()
    change(data)
    with pytest.raises(EnrichmentError):
        parse_instrument_info(data, stock(), NOW)


def test_non_equities_and_non_active_states_are_excluded():
    metadata = parse_instrument_info(payload(yval="305", state="IS"), stock(), NOW)
    assert metadata.instrument_type == "other"
    assert metadata.trading_status == "halted"


def test_explicit_sector_name_only():
    data = payload()
    data["instrumentInfo"]["sector"] = {"lSecVal": "فلزات"}
    assert parse_instrument_info(data, stock(), NOW).sector_name == "فلزات"


def test_bounded_rotating_candidates_and_cache():
    now = [NOW]
    calls = []

    def handle(request):
        code = request.url.path.split("/")[-1]
        calls.append(code)
        return httpx.Response(200, json=payload(code))

    async def run():
        enricher = OfficialEnricher(settings(enrichment_max_per_cycle=2),
                                   transport=httpx.MockTransport(handle), clock=lambda: now[0])
        try:
            original = snapshot([stock("123"), stock("456"), stock("789")])
            result = await enricher.enrich(original)
            assert sum(s.trading_status == "active" for s in result.stocks) == 2
            assert len(result.stocks) == 3
            result = await enricher.enrich(original)
            assert len(calls) == 3
            assert all(s.instrument_type == "equity" for s in result.stocks)
            now[0] += timedelta(seconds=31)
            await enricher.enrich(original)
            assert len(calls) == 5
        finally:
            await enricher.close()

    asyncio.run(run())


def test_failed_refresh_drops_status_but_keeps_daily_classification():
    now = [NOW]
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json=payload()) if len(calls) == 1 else httpx.Response(503)

    async def run():
        enricher = OfficialEnricher(settings(), transport=httpx.MockTransport(handle), clock=lambda: now[0])
        try:
            first = await enricher.enrich(snapshot())
            assert first.stocks[0].trading_status == "active"
            now[0] += timedelta(seconds=31)
            second = await enricher.enrich(snapshot())
            assert second.stocks[0].instrument_type == "equity"
            assert second.stocks[0].trading_status is None
            assert enricher.error_count == 1
        finally:
            await enricher.close()

    asyncio.run(run())


def test_cached_old_http_response_never_grants_tradability():
    async def run():
        enricher = OfficialEnricher(settings(), transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=payload(), headers={"Age": "31"})), clock=lambda: NOW)
        try:
            result = await enricher.enrich(snapshot())
            assert result.stocks[0].trading_status is None
            assert result.stocks[0].instrument_type is None
            assert enricher.error_count == 1
        finally:
            await enricher.close()

    asyncio.run(run())


def test_demo_and_disabled_enrichment_make_no_requests():
    def handle(request):
        raise AssertionError("Network request unexpectedly attempted")

    async def run():
        for config, data in [(settings(), replace(snapshot(), source="synthetic_demo")),
                             (settings(enrichment_enabled=False), snapshot())]:
            enricher = OfficialEnricher(config, transport=httpx.MockTransport(handle))
            try:
                assert await enricher.enrich(data) is data
            finally:
                await enricher.close()

    asyncio.run(run())


def test_non_candidate_not_requested_and_proxy_not_inherited(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")

    def handle(request):
        raise AssertionError("Noncandidate requested")

    async def run():
        enricher = OfficialEnricher(settings(), transport=httpx.MockTransport(handle))
        try:
            assert enricher._client._trust_env is False
            result = await enricher.enrich(snapshot([replace(stock(), real_buy_count=0)]))
            assert result.stocks[0].trading_status is None
        finally:
            await enricher.close()

    asyncio.run(run())


def test_enrichment_reports_safe_reason_without_request_url(caplog):
    def handle(request):
        return httpx.Response(403)
    async def run():
        enricher=OfficialEnricher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            result=await enricher.enrich(snapshot())
            assert result.stocks[0].trading_status is None
            assert enricher.last_errors==[{"inscode":"123","reason":"HTTP 403"}]
        finally:
            await enricher.close()
    asyncio.run(run())
    assert "HTTP 403" in caplog.text
    assert "https://" not in caplog.text


def test_enrichment_reports_missing_schema_field_without_inventing_metadata():
    data=payload()
    data["instrumentInfo"].pop("yVal")
    async def run():
        enricher=OfficialEnricher(settings(),transport=httpx.MockTransport(lambda r:httpx.Response(200,json=data)),clock=lambda:NOW)
        try:
            result=await enricher.enrich(snapshot())
            assert result.stocks[0].instrument_type is None
            assert enricher.last_errors[0]["reason"]=="Missing numeric instrument classification"
        finally:
            await enricher.close()
    asyncio.run(run())
