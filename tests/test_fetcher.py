"""Entirely synthetic legacy payloads; no requests to TSETMC are made."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from fetcher import (FetchError, PayloadError, StaleDataError, TSEFetcher,
                     parse_client_types, parse_market_watch, parse_orderbook)


def market_row(inscode="123", symbol="نمونه", clock="100000"):
    # Synthetic example: value fields are deliberately distinct to catch shifts.
    return ",".join([inscode, "IRO1SYNTH0001", symbol, "Synthetic equity", clock,
                     "990", "1000", "1010", "50", "20000", "20100000", "980",
                     "1020", "1000", "123", "10000", "88", "1", "27", "1030",
                     "970", "1000000", "300"])


MARKET = "header@metadata@" + market_row() + ";@123,1,2,3,1010,1020,4000,5000;@"
CLIENTS = "123,4,2,12000,8000,8,1,7000,13000;"
NOW = datetime(2026, 11, 2, 6, 30, tzinfo=timezone.utc)  # 10:00 Tehran


def settings(**changes):
    values = dict(market_url="https://tsetmc.invalid/market", client_url="https://tsetmc.invalid/clients",
                  timeout_seconds=2, retry_attempts=2, backoff_seconds=0,
                  max_source_skew_seconds=15, max_data_age_seconds=120)
    values.update(changes)
    return SimpleNamespace(**values)


def test_market_columns_and_orderbook_are_not_confused():
    rows = parse_market_watch(MARKET)
    assert set(rows) == {"123"}
    row = rows["123"]
    assert (row.symbol, row.sector_code, row.last_price, row.previous_close) == ("نمونه", "27", 1010, 1000)
    assert (row.total_volume, row.base_volume, row.turnover_rials, row.upper_limit) == (20000, 10000, 20100000, 1030)
    assert row.trade_count==50 and row.shares_outstanding==1_000_000
    assert row.day_low_price==980 and row.day_high_price==1020
    best = parse_orderbook(MARKET)["123"]
    assert (best.best_bid_volume, best.best_ask_volume, best.best_bid_price, best.best_ask_price) == (4000, 5000, 1010, 1020)
    assert parse_orderbook("@@" + market_row()) == {}


def test_clients_parse_real_columns():
    row = parse_client_types(CLIENTS)["123"]
    assert (row.real_buy_count, row.real_buy_volume, row.real_sell_count, row.real_sell_volume) == (4, 12000, 8, 7000)
    assert (row.institutional_buy_volume,row.institutional_sell_volume)==(8000,13000)
    assert (row.institutional_buy_count,row.institutional_sell_count)==(2,1)


@pytest.mark.parametrize("payload", ["", "   ", "<html>blocked</html>", "@@;", "1,2,3"])
def test_invalid_market_payloads_fail_closed(payload):
    with pytest.raises(PayloadError):
        parse_market_watch(payload)


@pytest.mark.parametrize("payload", ["", "<html>error</html>", "123,4,2,12000", "123,1.5,2,3,4,5,6,7,8", "123,4,2,nan,8,8,1,7000,13000"])
def test_invalid_client_payloads_fail_closed(payload):
    with pytest.raises(PayloadError):
        parse_client_types(payload)


def test_nonfinite_market_values_rejected():
    with pytest.raises(PayloadError):
        parse_market_watch(MARKET.replace(",1010,50,", ",nan,50,"))


def test_partial_row_in_market_section_rejected():
    with pytest.raises(PayloadError, match="Incomplete"):
        parse_market_watch("@@" + market_row() + ";456,IRO1MISSING,ناقص;")


def test_fetch_joins_by_inscode_and_leaves_unknown_metadata_unknown():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, text=CLIENTS if request.url.path == "/clients" else MARKET)

    async def run():
        fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(handle), clock=lambda: NOW)
        try:
            snapshot = await fetcher.fetch()
            assert len(snapshot.stocks) == 1
            stock = snapshot.stocks[0]
            assert stock.inscode == "123"
            assert stock.source_timestamp==NOW.isoformat()
            assert stock.day_low_price==980 and stock.day_high_price==1020
            assert stock.trade_count==50 and stock.institutional_buy_volume==8000
            assert stock.best_ask_volume == 5000
            assert stock.best_bid_price == 1010
            assert stock.best_ask_price == 1020
            assert stock.instrument_type is None
            assert stock.trading_status is None
            assert snapshot.timestamp == NOW
            assert all(request.headers.get("Connection") == "keep-alive" for request in requests)
        finally:
            await fetcher.close()

    asyncio.run(run())


def test_transient_throttle_retries_with_retry_after(monkeypatch):
    pauses = []
    calls = {"/market": 0}

    async def pause(delay):
        pauses.append(delay)

    monkeypatch.setattr("fetcher.asyncio.sleep", pause)

    def handle(request):
        if request.url.path == "/market":
            calls["/market"] += 1
            if calls["/market"] == 1:
                return httpx.Response(429, headers={"Retry-After": "3"})
            return httpx.Response(200, text=MARKET)
        return httpx.Response(200, text=CLIENTS)

    async def run():
        fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(handle), clock=lambda: NOW)
        try:
            await fetcher.fetch()
        finally:
            await fetcher.close()

    asyncio.run(run())
    assert calls["/market"] == 2
    assert pauses == [3]


def test_http_denial_not_retried():
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(403)

    async def run():
        fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(handle), clock=lambda: NOW)
        try:
            with pytest.raises(FetchError, match="403"):
                await fetcher.fetch()
        finally:
            await fetcher.close()

    asyncio.run(run())
    assert calls.count("/market") == 1


def test_old_market_clock_is_rejected():
    def handle(request):
        return httpx.Response(200, text=CLIENTS if request.url.path == "/clients" else MARKET.replace("100000", "090000", 1))

    async def run():
        fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(handle), clock=lambda: NOW)
        try:
            with pytest.raises(StaleDataError, match="HEven"):
                await fetcher.fetch()
        finally:
            await fetcher.close()

    asyncio.run(run())


def test_one_fresh_symbol_does_not_make_stale_individual_rows_current():
    mixed_market = "@@" + market_row() + ";" + market_row("456", "کهنه", "090000")
    mixed_clients = CLIENTS + "456,4,2,12000,8000,8,1,7000,13000;"

    def handle(request):
        return httpx.Response(200, text=mixed_clients if request.url.path == "/clients" else mixed_market)

    async def run():
        fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(handle), clock=lambda: NOW)
        try:
            snapshot = await fetcher.fetch()
            assert [stock.inscode for stock in snapshot.stocks] == ["123"]
        finally:
            await fetcher.close()

    asyncio.run(run())


def test_slow_source_skew_is_rejected():
    moments = iter([NOW, NOW + timedelta(seconds=30)])

    def handle(request):
        return httpx.Response(200, text=CLIENTS if request.url.path == "/clients" else MARKET)

    async def run():
        fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(handle), clock=lambda: next(moments))
        try:
            with pytest.raises(StaleDataError, match="far apart"):
                await fetcher.fetch()
        finally:
            await fetcher.close()

    asyncio.run(run())


def test_direct_client_does_not_inherit_system_proxy(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(lambda _: httpx.Response(200)))
    assert fetcher._client._trust_env is False
    asyncio.run(fetcher.close())


def test_long_retry_after_does_not_freeze_engine_or_retry_early():
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "600"})

    async def run():
        fetcher = TSEFetcher(settings(), transport=httpx.MockTransport(handle), clock=lambda: NOW)
        try:
            with pytest.raises(FetchError, match="long Retry-After"):
                await fetcher._get(settings().market_url)
            with pytest.raises(FetchError, match="cooldown"):
                await fetcher._get(settings().market_url)
        finally:
            await fetcher.close()

    asyncio.run(run())
    assert calls == ["/market"]


def test_future_instrument_does_not_reject_fresh_matching_rows():
    market="@@"+market_row()+";"+market_row("456","آینده","153000")
    clients=CLIENTS+"456,4,2,12000,8000,8,1,7000,13000;"
    def handle(request):
        return httpx.Response(200,text=clients if request.url.path=="/clients" else market)
    async def run():
        fetcher=TSEFetcher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            snapshot=await fetcher.fetch()
            assert [s.inscode for s in snapshot.stocks]==["123"]
            assert snapshot.timestamp==NOW
            assert fetcher.last_diagnostics["future_rows"]==1
            assert fetcher.last_diagnostics["fresh_matched_rows"]==1
        finally:
            await fetcher.close()
    asyncio.run(run())


def test_only_future_matching_rows_are_still_rejected():
    market="@@"+market_row("456","آینده","153000")
    clients="456,4,2,12000,8000,8,1,7000,13000;"
    def handle(request):
        return httpx.Response(200,text=clients if request.url.path=="/clients" else market)
    async def run():
        fetcher=TSEFetcher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            with pytest.raises(StaleDataError,match="No fresh matched HEven"):
                await fetcher.fetch()
            assert fetcher.last_diagnostics["future_rows"]==1
            assert fetcher.last_diagnostics["fresh_matched_rows"]==0
        finally:
            await fetcher.close()
    asyncio.run(run())


def test_fresh_unmatched_rows_cannot_mask_stale_client_matches():
    market="@@"+market_row()+";"+market_row("456","کهنه","090000")
    clients="456,4,2,12000,8000,8,1,7000,13000;"
    def handle(request):
        return httpx.Response(200,text=clients if request.url.path=="/clients" else market)
    async def run():
        fetcher=TSEFetcher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            with pytest.raises(StaleDataError):
                await fetcher.fetch()
            assert fetcher.last_diagnostics["fresh_rows"]==1
            assert fetcher.last_diagnostics["fresh_matched_rows"]==0
        finally:
            await fetcher.close()
    asyncio.run(run())


def test_observed_full_26_column_yval_classification_does_not_invent_state():
    # The older 23-column fixture remains unclassified; only the observed full
    # contract and a supported common-share identifier establish classification.
    full=market_row().split(',')+['','','N1']
    assert parse_market_watch('@@'+','.join(full))['123'].instrument_type=='equity'
    full[22]='305'
    assert parse_market_watch('@@'+','.join(full))['123'].instrument_type=='unsupported'
    assert parse_market_watch('@@'+market_row())['123'].instrument_type is None
    full[22]='300'; full[1]='IRR1RIGHTS001'
    assert parse_market_watch('@@'+','.join(full))['123'].instrument_type=='unsupported'
    for yval,prefix in [('303','IRO3'),('309','IRO7')]:
        full[22]=yval;full[1]=prefix+'SYNTH001'
        assert parse_market_watch('@@'+','.join(full))['123'].instrument_type=='equity'


def test_provider_clock_alignment_keeps_true_source_freshness_and_audit():
    import email.utils
    settings_ = settings(clock_source='provider',max_clock_offset_seconds=120)
    market='@@'+market_row(clock='100110')
    date_header=email.utils.format_datetime(NOW+timedelta(seconds=78),usegmt=True)
    def handle(request):
        return httpx.Response(200,text=CLIENTS if request.url.path=='/clients' else market,headers={'Date':date_header})
    async def run():
        fetcher=TSEFetcher(settings_,transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            snapshot=await fetcher.fetch()
            assert len(snapshot.stocks)==1
            assert snapshot.timestamp<NOW
            assert snapshot.clock_info['mode']=='provider'
            assert 78<snapshot.clock_info['offset_seconds']<81
        finally:await fetcher.close()
    asyncio.run(run())


def test_inconsistent_provider_clocks_do_not_silently_align():
    import email.utils
    settings_ = settings(clock_source='provider',max_clock_offset_seconds=120)
    def handle(request):
        provider=NOW+timedelta(seconds=78 if request.url.path=='/market' else 0)
        return httpx.Response(200,text=CLIENTS if request.url.path=='/clients' else MARKET,
                              headers={'Date':email.utils.format_datetime(provider,usegmt=True)})
    async def run():
        fetcher=TSEFetcher(settings_,transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            with pytest.raises(StaleDataError,match='inconsistent'):
                await fetcher.fetch()
        finally:await fetcher.close()
    asyncio.run(run())
