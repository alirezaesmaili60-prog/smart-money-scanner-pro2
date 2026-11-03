"""One-shot diagnostic, synthetic HTTP only."""
import asyncio
from datetime import datetime,timezone
import json

import httpx
import pytest

from config import Settings
from diagnose_live import diagnose,main,windows_clock_status

NOW=datetime(2026,11,3,6,30,tzinfo=timezone.utc)
MARKET="@@"+",".join(["123","IRO1SYNTH0001","نمونه","Synthetic","100000","990","1000","1010",
                         "50","20000","20100000","980","1020","1000","0","10000","0","1",
                         "27","1030","970","1000000","300"])
CLIENTS="123,4,2,12000,8000,8,1,7000,13000;"
INFO={"instrumentInfo":{"insCode":"123","lVal18AFC":"نمونه","yVal":300,
                         "instrumentState":{"cEtaval":"A","dEven":20261103,"hEven":90000}}}


def test_diagnostic_captures_public_bodies_clocks_and_metadata_without_secrets(monkeypatch):
    monkeypatch.setenv("TSE_TELEGRAM_TOKEN","secret-token-not-to-export")
    monkeypatch.setenv("TSE_TELEGRAM_CHAT_ID","secret-chat-not-to-export")
    monkeypatch.setenv("HTTPS_PROXY","http://127.0.0.1:1")
    calls=[]
    def handle(request):
        calls.append(request)
        if "Instrument/GetInstrumentInfo" in request.url.path:
            assert request.headers["cache-control"]=="no-cache"
            assert request.headers["accept"]=="application/json"
            return httpx.Response(200,json=INFO,headers={"Age":"0"})
        body=CLIENTS if "ClientTypeAll" in request.url.path else MARKET
        return httpx.Response(200,text=body,headers={"Date":"Tue, 03 Nov 2026 06:30:00 GMT","Set-Cookie":"do-not-export"})
    report=asyncio.run(diagnose(Settings.from_env(),transport=httpx.MockTransport(handle),clock=lambda:NOW))
    assert len(calls)==3
    assert report["market_clock"]["fresh_matched_rows"]==1
    assert report["instrument_probe"]["parsed"]["trading_status"]=="active"
    assert report["responses"]["market"]["body"]==MARKET
    encoded=json.dumps(report)
    assert "secret-token" not in encoded and "secret-chat" not in encoded
    assert "do-not-export" not in encoded


def test_mismatching_instrument_schema_is_saved_for_diagnosis():
    def handle(request):
        if "Instrument/GetInstrumentInfo" in request.url.path:
            return httpx.Response(200,json={"unexpected":True})
        return httpx.Response(200,text=CLIENTS if "ClientTypeAll" in request.url.path else MARKET)
    report=asyncio.run(diagnose(Settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW))
    assert report["instrument_probe"]["validation_error"]=="Missing instrumentInfo object"
    assert "unexpected" in report["responses"]["instrument_info"]["body"]


def test_diagnostic_does_not_probe_more_after_rate_limit():
    calls=[]
    def handle(request):
        calls.append(request)
        if "ClientTypeAll" in request.url.path:
            return httpx.Response(429,headers={"Retry-After":"3600"})
        return httpx.Response(200,text=MARKET)
    report=asyncio.run(diagnose(Settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW))
    assert len(calls)==2
    assert "skipped" in report["instrument_probe"]["validation_error"]


def test_diagnostic_applies_metadata_cache_age_limit():
    def handle(request):
        if "Instrument/GetInstrumentInfo" in request.url.path:
            return httpx.Response(200,json=INFO,headers={"Age":"90"})
        return httpx.Response(200,text=CLIENTS if "ClientTypeAll" in request.url.path else MARKET)
    report=asyncio.run(diagnose(Settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW))
    assert "cached too long" in report["instrument_probe"]["validation_error"]


def test_diagnostic_requires_local_ack(monkeypatch):
    monkeypatch.setattr("sys.argv",["diagnose_live.py"])
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code==2


def test_diagnostic_captures_separate_state_and_server_clock_comparison():
    from datetime import timedelta
    data=json.loads(json.dumps(INFO))
    data['instrumentInfo'].pop('instrumentState')
    calls=[]
    def handle(request):
        calls.append(request)
        headers={'Date':'Tue, 03 Nov 2026 06:31:18 GMT'}
        if 'GetClosingPriceInfo' in request.url.path:
            return httpx.Response(200,json={'closingPriceInfo':{'insCode':'123','instrumentState':{'insCode':None,'dEven':20261103,'hEven':90000,'cEtaval':'A'}}},headers=headers)
        if 'GetInstrumentInfo' in request.url.path:
            return httpx.Response(200,json=data,headers=headers)
        return httpx.Response(200,text=CLIENTS if 'ClientTypeAll' in request.url.path else MARKET,headers=headers)
    report=asyncio.run(diagnose(Settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW))
    assert len(calls)==4
    assert report['instrument_probe']['parsed']['trading_status']=='active'
    assert report['responses']['market']['http_date_minus_local_seconds']==78
    assert 'closing_price_info' in report['responses']


def test_diagnostic_state_route_fallback_uses_exchange_date():
    info=json.loads(json.dumps(INFO));info['instrumentInfo'].pop('instrumentState')
    calls=[]
    def handle(request):
        calls.append(request.url.path)
        if 'GetInstrumentInfo' in request.url.path:return httpx.Response(200,json=info)
        if 'GetClosingPriceInfo' in request.url.path:return httpx.Response(404)
        if 'GetInstrumentState' in request.url.path:
            assert request.url.path=='/api/MarketData/GetInstrumentState/123/20261103'
            return httpx.Response(200,json={'instrumentState':[{'insCode':'123','dEven':20261103,'hEven':90000,'cEtaval':'A'}]})
        return httpx.Response(200,text=CLIENTS if 'ClientTypeAll' in request.url.path else MARKET)
    report=asyncio.run(diagnose(Settings(),transport=httpx.MockTransport(handle),clock=lambda:NOW))
    assert len(calls)==5
    assert report['instrument_probe']['parsed']['trading_status']=='active'


def test_windows_clock_query_is_read_only_and_does_not_export_raw_names():
    from types import SimpleNamespace
    commands=[]
    def runner(command,**kwargs):
        commands.append(command)
        assert kwargs['timeout']==5
        return SimpleNamespace(returncode=0,stdout='Source: secret-domain-controller.internal\nPhase Offset: -0.01234s\nTime since Last Good Sync Time: 123.4s\nLeap Indicator: 0(no warning)\n')
    result=windows_clock_status(system='Windows',runner=runner)
    assert commands==[['w32tm','/query','/status','/verbose']]
    assert result['phase_offset_seconds']==-.01234
    assert result['seconds_since_last_good_sync']==123.4
    assert result['source_category']=='other_configured_source'
    assert 'secret-domain' not in json.dumps(result)


def test_clock_service_unavailable_is_not_fatal():
    from types import SimpleNamespace
    assert windows_clock_status(system='Windows',runner=lambda *a,**kw:SimpleNamespace(returncode=5,stdout='private failure'))=={'status':'query_failed','exit_code':5}
    assert windows_clock_status(system='Linux')=={'status':'not_windows'}
