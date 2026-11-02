"""Synthetic API contracts only; never contacts TSETMC."""
import asyncio
from dataclasses import asdict, replace
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from config import Settings
from history import (HistoryClient, HistoryError, HistoryStore, download_history,
                     cached_responses, main, parse_clients, parse_prices, save_response, session_date)


def price_payload():
    return {"closingPriceDaily": [dict(insCode=123, dEven=20250104, priceFirst=100,
        priceMax=110, priceMin=90, pClosing=103, pDrCotVal=105, priceYesterday=99,
        qTotTran5J=1000, qTotCap=103000, zTotTran=20)]}


def client_payload():
    return {"clientType": [dict(insCode=123, recDate="2025-01-04T00:00:00", buy_I_Volume=800,
        sell_I_Volume=200, buy_CountI=10, sell_CountI=20, buy_N_Volume=200,
        sell_N_Volume=800, buy_CountN=2, sell_CountN=3)]}


def test_parse_daily_units_dates_and_counts():
    p = parse_prices(price_payload(), "123")[0]
    c = parse_clients(client_payload(), "123")[0]
    assert p.trading_date == c.trading_date == "2025-01-04"
    assert p.close_price == 103 and p.last_price == 105
    assert p.volume == 1000 and p.turnover_rials == 103000
    assert c.real_buy_volume == 800 and c.real_sell_count == 20
    assert c.institutional_buy_count == 2


@pytest.mark.parametrize("mutation", [
    lambda r: r.pop("qTotTran5J"), lambda r: r.update(pClosing=float("nan")),
    lambda r: r.update(dEven=20250230), lambda r: r.update(insCode=999),
    lambda r: r.update(priceMin=109), lambda r: r.update(zTotTran=1.5),
    lambda r: r.update(qTotTran5J=True), lambda r: r.update(recDate="2025-01-05"),
])
def test_invalid_history_fails_closed(mutation):
    data = price_payload()
    mutation(data["closingPriceDaily"][0])
    with pytest.raises(ValueError):
        parse_prices(data, "123")


@pytest.mark.parametrize("data", [{}, {"closingPriceDaily": []}, {"closingPriceDaily": "bad"}])
def test_missing_history_not_fabricated(data):
    with pytest.raises(HistoryError):
        parse_prices(data, "123")


def test_duplicate_dates_rejected():
    data = price_payload()
    data["closingPriceDaily"] *= 2
    with pytest.raises(HistoryError):
        parse_prices(data, "123")


def test_store_upsert_audit_provenance_and_windows_release(tmp_path):
    path = tmp_path / "cache.sqlite3"
    store = HistoryStore(path)
    prices, clients = parse_prices(price_payload(), "123"), parse_clients(client_payload(), "123")
    try:
        store.save(prices, clients)
        store.save(prices, clients)
        p, c, source = store.load("123")
        assert len(p) == len(c) == 1
        assert p[0] == prices[0] and source == ["tsetmc_daily_api"]
        with pytest.raises(HistoryError, match="mix"):
            store.save(prices, clients, source="synthetic_demo")
    finally:
        store.close()
    path.unlink()  # On Windows, this catches retained reader/engine handles too.


def test_http_mock_proxies_search_and_download(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    requests = []
    async def no_wait(_):
        pass
    monkeypatch.setattr("history.asyncio.sleep", no_wait)

    def handle(request):
        requests.append(request)
        if "GetInstrumentSearch" in request.url.path:
            return httpx.Response(200, json={"instrumentSearch": [{"insCode":123,"lVal18AFC":"نمونه"}]})
        return httpx.Response(200, json=price_payload() if "ClosingPrice" in request.url.path else client_payload())

    async def run():
        client = HistoryClient(Settings(), transport=httpx.MockTransport(handle))
        try:
            assert (await client.search("نمونه"))[0]["inscode"] == "123"
            p, c = await client.download("123")
            assert parse_prices(p, "123") and parse_clients(c, "123")
            assert client.client._trust_env is False
            assert all(r.url.host == "cdn.tsetmc.com" for r in requests)
        finally:
            await client.close()
    asyncio.run(run())


def test_retry_after_and_long_cooldown(monkeypatch):
    pauses, calls = [], []
    async def sleep(delay):
        pauses.append(delay)
    monkeypatch.setattr("history.asyncio.sleep", sleep)
    def handle(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After":"2"}) if len(calls) == 1 else httpx.Response(200, json=price_payload())
    async def run():
        client = HistoryClient(Settings(), transport=httpx.MockTransport(handle))
        try:
            assert await client.get("test")
        finally:
            await client.close()
        client = HistoryClient(Settings(), transport=httpx.MockTransport(lambda r: httpx.Response(429,headers={"Retry-After":"3600"})))
        try:
            with pytest.raises(HistoryError, match="cooldown"):
                await client.get("test")
        finally:
            await client.close()
    asyncio.run(run())
    assert pauses == [2]


def test_download_cache_range_raw_and_no_live_requests(tmp_path, monkeypatch):
    async def download(self, code):
        assert code == "123"
        return price_payload(), client_payload()
    async def sleep(_):
        pass
    monkeypatch.setattr(HistoryClient, "download", download)
    monkeypatch.setattr("history.asyncio.sleep", sleep)
    args = SimpleNamespace(search=None, inscode=["123"], start=date(2025,1,1), end=date(2025,2,1),
                           database=tmp_path/"history.sqlite3", raw_dir=tmp_path/"raw")
    result = asyncio.run(download_history(args, Settings()))
    assert result["instruments"][0]["matched_days"] == 1
    assert result["today_excluded"] is True
    assert len(list((tmp_path/"raw").glob("123/*.json"))) == 2


def test_history_requires_explicit_local_ack_before_network(monkeypatch):
    monkeypatch.setattr("sys.argv", ["history.py", "--search", "نمونه"])
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code == 2


def test_current_day_is_excluded_even_if_requested(tmp_path,monkeypatch):
    from datetime import datetime
    from config import TEHRAN
    today = datetime.now(TEHRAN).date()
    p, c = price_payload(), client_payload()
    p["closingPriceDaily"][0]["dEven"] = int(today.strftime("%Y%m%d"))
    c["clientType"][0]["recDate"] = today.isoformat()
    async def download(self, code):
        return p,c
    monkeypatch.setattr(HistoryClient,"download",download)
    args=SimpleNamespace(search=None,inscode=["123"],start=today,end=today,
                         database=tmp_path/"current.sqlite3",raw_dir=tmp_path/"raw")
    with pytest.raises(HistoryError,match="No completed"):
        asyncio.run(download_history(args,Settings()))


def test_request_schema_error_and_denial_visible_no_silent_fallback():
    async def run():
        for response in [httpx.Response(403),httpx.Response(200,text="<html>not data</html>")]:
            client=HistoryClient(Settings(),transport=httpx.MockTransport(lambda r:response))
            try:
                with pytest.raises(HistoryError):
                    await client.get("test")
            finally:
                await client.close()
    asyncio.run(run())


@pytest.mark.parametrize("previous,low,high,reference", [(100,110,110,108),(120,110,110,112)])
def test_tse_reference_close_can_lie_outside_traded_range(previous,low,high,reference):
    data=price_payload()
    data["closingPriceDaily"][0].update(priceYesterday=previous,priceMin=low,priceMax=high,
                                       priceFirst=110,pDrCotVal=110,pClosing=reference)
    parsed=parse_prices(data,"123")[0]
    assert parsed.close_price==reference
    assert parsed.last_price==110


@pytest.mark.parametrize("change", [{"pClosing":120},{"pDrCotVal":111},{"priceFirst":89},{"pClosing":0},{"zTotTran":0}])
def test_still_rejects_impossible_prices_and_has_row_date(change):
    data=price_payload()
    data["closingPriceDaily"][0].update(change)
    with pytest.raises(HistoryError,match="123 2025-01-04"):
        parse_prices(data,"123")


def test_filter_requested_period_before_financial_validation():
    data=price_payload()
    old=dict(data["closingPriceDaily"][0],dEven=20240101,pClosing=1000000)
    data["closingPriceDaily"].append(old)
    with pytest.raises(HistoryError,match="2024-01-01"):
        parse_prices(data,"123")
    assert len(parse_prices(data,"123",start=date(2025,1,1),end=date(2025,1,31)))==1
    client_data=client_payload()
    client_data["clientType"].append(dict(client_data["clientType"][0],recDate="2024-01-01",buy_CountI=-1))
    assert len(parse_clients(client_data,"123",start=date(2025,1,1)))==1


def test_import_raw_cache_offline_without_http_client(tmp_path,monkeypatch):
    raw=tmp_path/"raw"
    save_response(raw,"123","prices",price_payload())
    save_response(raw,"123","clients",client_payload())
    def forbidden(*a,**kw):
        pytest.fail("Offline cache import constructed a network client")
    monkeypatch.setattr("history.HistoryClient",forbidden)
    args=SimpleNamespace(search=None,inscode=["123"],start=date(2025,1,1),end=date(2025,2,1),
                         raw_dir=raw,database=tmp_path/"import.sqlite3",from_cache=True)
    result=asyncio.run(download_history(args,Settings()))
    assert result["from_local_cache"] is True
    assert result["instruments"][0]["matched_days"]==1


def test_cache_checksum_and_missing_pair_are_not_silently_bypassed(tmp_path):
    import json
    price_file=save_response(tmp_path,"123","prices",price_payload())
    with pytest.raises(HistoryError,match="No saved clients"):
        cached_responses(tmp_path,"123")
    save_response(tmp_path,"123","clients",client_payload())
    document=json.loads(price_file.read_text(encoding="utf-8"))
    document["payload"]["closingPriceDaily"][0]["pClosing"]=100
    price_file.write_text(json.dumps(document),encoding="utf-8")
    with pytest.raises(HistoryError,match="checksum"):
        cached_responses(tmp_path,"123")


def test_cache_rejects_mismatched_acquisition_times(tmp_path):
    import json
    from datetime import datetime,timedelta
    save_response(tmp_path,"123","prices",price_payload())
    clients_file=save_response(tmp_path,"123","clients",client_payload())
    document=json.loads(clients_file.read_text(encoding="utf-8"))
    document["fetched_at"]=(datetime.fromisoformat(document["fetched_at"])-timedelta(days=1)).isoformat()
    clients_file.write_text(json.dumps(document),encoding="utf-8")
    with pytest.raises(HistoryError,match="matching acquisition"):
        cached_responses(tmp_path,"123")


def official_client_payload():
    data=client_payload()
    row=data["clientType"][0]
    row["recDate"]=20250104
    for old,new in [("buy_CountI","buy_I_Count"),("sell_CountI","sell_I_Count"),
                    ("buy_CountN","buy_N_Count"),("sell_CountN","sell_N_Count")]:
        row[new]=row.pop(old)
    row["buy_I_Count"]=10.0  # Integral JSON float is valid in actual responses.
    return data


def test_official_api_count_keys_and_numeric_recdate():
    parsed=parse_clients(official_client_payload(),"123")[0]
    assert parsed.trading_date=="2025-01-04"
    assert (parsed.real_buy_count,parsed.real_sell_count)==(10,20)
    assert (parsed.institutional_buy_count,parsed.institutional_sell_count)==(2,3)


@pytest.mark.parametrize("changes", [{"buy_I_Count":None},{"buy_I_Count":True},{"buy_I_Count":1.5},
                                     {"sell_N_Count":-1},{"buy_CountI":11}])
def test_official_counts_fail_closed_with_context(changes):
    data=official_client_payload()
    data["clientType"][0].update(changes)
    with pytest.raises(HistoryError,match="123 2025-01-04"):
        parse_clients(data,"123")


def test_matching_legacy_and_official_counts_are_accepted():
    data=official_client_payload()
    data["clientType"][0]["buy_CountI"]=10
    assert parse_clients(data,"123")[0].real_buy_count==10


@pytest.mark.parametrize("value", [20250104,"20250104","2025-01-04","2025-01-04T00:00:00"])
def test_recdate_supported_calendar_formats(value):
    assert session_date({"recDate":value})=="2025-01-04"


@pytest.mark.parametrize("value", [True,20250104.0,20250230,"2025-01-04garbage"])
def test_recdate_invalid_formats_not_truncated_or_coerced(value):
    with pytest.raises(ValueError):
        session_date({"recDate":value})


def test_official_cache_import_covers_only_traded_days(tmp_path,monkeypatch):
    raw=tmp_path/"raw"
    prices=price_payload()
    prices["closingPriceDaily"].append(dict(prices["closingPriceDaily"][0],dEven=20250105,qTotTran5J=0,zTotTran=0))
    save_response(raw,"123","prices",prices)
    save_response(raw,"123","clients",official_client_payload())
    def forbidden(*a,**kw):
        pytest.fail("Cache import attempted to construct HTTP client")
    monkeypatch.setattr("history.HistoryClient",forbidden)
    args=SimpleNamespace(search=None,inscode=["123"],start=date(2025,1,1),end=date(2025,2,1),
                         raw_dir=raw,database=tmp_path/"official.sqlite3",from_cache=True)
    report=asyncio.run(download_history(args,Settings()))["instruments"][0]
    assert report["price_days"]==2 and report["client_days"]==1
    assert report["traded_price_days"]==report["matched_traded_days"]==1
    assert report["traded_days_missing_clients"]==[]
    assert report["non_trading_price_rows"]==1
    assert report["coverage"]=="matched_traded_price_days"
