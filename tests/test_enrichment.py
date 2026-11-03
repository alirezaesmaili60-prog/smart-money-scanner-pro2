"""Synthetic JSON contract tests only; no official endpoints are contacted."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from domain import MarketSnapshot, StockSnapshot
from enrichment import EnrichmentError, OfficialEnricher, parse_closing_price_state, parse_instrument_info,parse_instrument_state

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


def test_info_without_state_preserves_classification_only():
    data=payload()
    data["instrumentInfo"].pop("instrumentState")
    result=parse_instrument_info(data,stock(),NOW)
    assert result.instrument_type=="equity"
    assert result.trading_status is None and result.state_changed_at is None


def test_separate_state_list_uses_latest_event_not_first_active():
    events={"instrumentState":[{"insCode":"123","dEven":20261031,"hEven":90000,"cEtaval":"A"},
                               {"insCode":"123","dEven":20261102,"hEven":95900,"cEtaval":"IS"}]}
    status,at=parse_instrument_state(events,"123",NOW)
    assert status=="halted" and at.astimezone(ZoneInfo('Asia/Tehran')).hour==9
    events["instrumentState"].reverse()
    assert parse_instrument_state(events,"123",NOW)==(status,at)


@pytest.mark.parametrize("states", [[],[{"insCode":"456","dEven":20261031,"hEven":90000,"cEtaval":"A"}],
    [{"insCode":"123","dEven":20261103,"hEven":90000,"cEtaval":"A"}],
    [{"dEven":20261031,"hEven":90000,"cEtaval":"A"},{"dEven":20261031,"hEven":90000,"cEtaval":"IS"}],
    [{"cEtaval":"A"}], [{"dEven":0,"hEven":0,"cEtaval":"A"}]])
def test_separate_state_empty_invalid_future_or_conflicting_is_rejected(states):
    with pytest.raises(EnrichmentError):
        parse_instrument_state({"instrumentState":states},"123",NOW)


def test_separate_state_request_and_sector_propagation():
    data=payload()
    data["instrumentInfo"].pop("instrumentState")
    data["instrumentInfo"]["sector"]={"cSecVal":"27 ","lSecVal":"فلزات"}
    calls=[]
    def handle(request):
        calls.append(request.url.path)
        if "GetClosingPriceInfo" in request.url.path:
            return httpx.Response(200,json={"closingPriceInfo":{"insCode":"123","instrumentState":{"insCode":None,"dEven":20261031,"hEven":90000,"cEtaval":"A"}}})
        return httpx.Response(200,json=data)
    async def run():
        enricher=OfficialEnricher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            peer=replace(stock("456"),instrument_type="equity",real_buy_count=100000)
            result=await enricher.enrich(snapshot([stock(),peer]))
            assert result.stocks[0].trading_status=="active"
            assert result.stocks[1].trading_status is None
            assert all(s.sector_name=="فلزات" for s in result.stocks)
            assert len(calls)==2
            assert calls[-1]=="/api/ClosingPrice/GetClosingPriceInfo/123"
        finally:
            await enricher.close()
    asyncio.run(run())


def test_failed_separate_state_keeps_classification_but_never_active():
    data=payload()
    data["instrumentInfo"].pop("instrumentState")
    def handle(request):
        return httpx.Response(403) if "GetClosingPriceInfo" in request.url.path else httpx.Response(200,json=data)
    async def run():
        enricher=OfficialEnricher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            result=await enricher.enrich(snapshot())
            assert result.stocks[0].instrument_type=="equity"
            assert result.stocks[0].trading_status is None
            assert enricher.last_errors[0]["reason"]=="HTTP 403"
        finally:
            await enricher.close()
    asyncio.run(run())


@pytest.mark.parametrize("yval,prefix",[(300,"IRO1"),(303,"IRO3"),(309,"IRO7")])
def test_common_share_families_and_identifier_agreement(yval,prefix):
    data=payload(yval=yval)
    data["instrumentInfo"]["instrumentID"]=prefix+"SYNTH001"
    assert parse_instrument_info(data,stock(),NOW).instrument_type=="equity"
    data["instrumentInfo"]["instrumentID"]="IRR1RIGHTS01"
    with pytest.raises(EnrichmentError,match="identifier mismatch"):
        parse_instrument_info(data,stock(),NOW)


def test_sdk_state_route_fallback_requires_date_and_marketdata_namespace():
    data=payload();data['instrumentInfo'].pop('instrumentState')
    calls=[]
    def handle(request):
        calls.append(request.url.path)
        if 'GetInstrumentInfo' in request.url.path:return httpx.Response(200,json=data)
        if 'GetClosingPriceInfo' in request.url.path:return httpx.Response(404)
        assert request.url.path=='/api/MarketData/GetInstrumentState/123/20261102'
        return httpx.Response(200,json={'instrumentState':[{'insCode':'123','dEven':20261102,'hEven':90000,'cEtaval':'A'}]})
    async def run():
        enricher=OfficialEnricher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            result=await enricher.enrich(snapshot())
            assert result.stocks[0].trading_status=='active'
            assert len(calls)==3
        finally:await enricher.close()
    asyncio.run(run())


def test_bad_current_state_never_falls_back_to_older_active_history():
    data=payload();data['instrumentInfo'].pop('instrumentState')
    calls=[]
    def handle(request):
        calls.append(request.url.path)
        if 'GetInstrumentInfo' in request.url.path:return httpx.Response(200,json=data)
        assert 'GetClosingPriceInfo' in request.url.path
        return httpx.Response(200,json={'closingPriceInfo':{'insCode':'123','instrumentState':{'cEtaval':'IS','dEven':0,'hEven':0}}})
    async def run():
        enricher=OfficialEnricher(settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW)
        try:
            result=await enricher.enrich(snapshot())
            assert result.stocks[0].trading_status is None
            assert len(calls)==2
        finally:await enricher.close()
    asyncio.run(run())


def test_current_state_cannot_belong_to_another_instrument():
    with pytest.raises(EnrichmentError,match='identity mismatch'):
        parse_closing_price_state({'closingPriceInfo':{'insCode':'456','instrumentState':{'dEven':20261031,'hEven':90000,'cEtaval':'A'}}},'123',NOW)


def placeholder_quote():
    return {'closingPriceInfo':{'insCode':'0','priceYesterday':100000,'finalLastDate':20261102,'lastHEven':100000,
                               'instrumentState':{'insCode':None,'dEven':0,'hEven':0,'cEtaval':'A '}}}


def test_observed_placeholder_current_state_needs_request_and_market_binding():
    data=placeholder_quote()
    with pytest.raises(EnrichmentError,match='verified request'):
        parse_closing_price_state(data,'123',NOW)
    status,changed=parse_closing_price_state(data,'123',NOW,allow_request_bound_placeholder=True,expected_stock=stock())
    assert status=='active' and changed is None


@pytest.mark.parametrize('change',[{'priceYesterday':99999},{'lastHEven':110000},{'lastHEven':95000},{'finalLastDate':20261031}])
def test_placeholder_state_bad_anchor_or_freshness_does_not_activate(change):
    data=placeholder_quote();data['closingPriceInfo'].update(change)
    with pytest.raises(EnrichmentError):
        parse_closing_price_state(data,'123',NOW,allow_request_bound_placeholder=True,expected_stock=stock())


def test_placeholder_current_halt_and_foreign_state_identity():
    data=placeholder_quote();data['closingPriceInfo']['instrumentState']['cEtaval']='IS'
    assert parse_closing_price_state(data,'123',NOW,allow_request_bound_placeholder=True,expected_stock=stock())[0]=='halted'
    data['closingPriceInfo']['instrumentState']['insCode']='456'
    with pytest.raises(EnrichmentError,match='identity mismatch'):
        parse_closing_price_state(data,'123',NOW,allow_request_bound_placeholder=True,expected_stock=stock())
