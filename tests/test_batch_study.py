"""Frozen-cohort/split checks with synthetic contracts, never live requests."""
import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import date
import json
from types import SimpleNamespace

import httpx
import pytest

from batch_study import (aggregate, ensure_protocol, evaluate_periods, fingerprint,
                         new_protocol, resolve, run_batch, run_demo)
from config import Settings
from daily_backtest import seed_demo,study
from history import HistoryClient,HistoryStore

TODAY=date(2026,11,2)
COSTS={"buy_cost_bps":None,"sell_cost_bps":None,"slippage_bps":None}


@pytest.fixture
def sample(tmp_path):
    store=HistoryStore(tmp_path/"demo.sqlite3")
    try:
        seed_demo(store)
        p,c,_=store.load("DEMO")
        return p,c
    finally:
        store.close()


def test_split_excludes_cross_boundary_trades_and_retains_warmup(sample):
    p,c=sample
    end=date.fromisoformat(p[70].trading_date)
    reference=study(p,c,Settings(),signal_start=date.fromisoformat(p[0].trading_date),
                    signal_end=end,evaluation_end=end)
    assert reference["signals"]==2 and reference["evaluated"]==1
    assert reference["skipped"][0]["reason"]=="insufficient_future_sessions"
    start=date.fromisoformat(p[71].trading_date)
    comparison=study(p,c,Settings(),signal_start=start,signal_end=date.fromisoformat(p[-1].trading_date),
                     evaluation_end=date.fromisoformat(p[-1].trading_date))
    assert comparison["signals"]==1 and comparison["evaluated"]==1
    assert comparison["excluded_days"].get("insufficient_prior_sessions",0)==0
    assert comparison["trades"][0]["date"]==p[100].trading_date
    assert all(t["exit_date"]<=end.isoformat() for t in reference["trades"])
    assert all(t["date"]>=start.isoformat() for t in comparison["trades"])


def test_future_price_changes_do_not_change_reference_result(sample):
    p,c=sample
    boundary=date.fromisoformat(p[60].trading_date)
    before=study(p,c,Settings(),signal_end=boundary,evaluation_end=boundary)
    changed=[replace(row,last_price=row.last_price*10,close_price=row.close_price*10) if date.fromisoformat(row.trading_date)>boundary else row for row in p]
    assert study(changed,c,Settings(),signal_end=boundary,evaluation_end=boundary)==before


def test_threshold_counts_match_all_and_denominator(sample):
    result=study(*sample,Settings())
    assert result["threshold_pass_days"]["all"]==result["signals"]==3
    assert result["eligible_days_checked"]==90
    assert all(0<=n<=90 for n in result["threshold_pass_days"].values())


def test_protocol_freeze_reuse_edit_and_cost_checks(tmp_path):
    protocol=ensure_protocol(tmp_path,TODAY,COSTS)
    assert protocol["study_options"]["holding_sessions"]==5
    assert protocol["rules"]["buyer_power_min"]==2
    assert protocol["periods"][-1]["start"]=="2026-11-03"
    assert ensure_protocol(tmp_path,date(2026,11,4),COSTS)==protocol
    with pytest.raises(ValueError,match="Costs differ"):
        ensure_protocol(tmp_path,TODAY,{**COSTS,"buy_cost_bps":100})
    (tmp_path/"protocol.json").write_text(json.dumps({**protocol,"rules":{"buyer_power_min":1}}),encoding="utf-8")
    with pytest.raises(ValueError,match="changed"):
        ensure_protocol(tmp_path,TODAY,COSTS)


@pytest.mark.parametrize("cost",[-1,float("nan"),10000])
def test_invalid_cost_rejected_before_network(tmp_path,cost):
    with pytest.raises(ValueError):
        ensure_protocol(tmp_path,TODAY,{**COSTS,"slippage_bps":cost})


def test_exact_resolution_ambiguous_matches_never_first_picked():
    async def run():
        async def search(query):
            return [{"inscode":"123","symbol":"فولادح"},{"inscode":"456","symbol":"فولاد"}]
        client=SimpleNamespace(search=search)
        assert await resolve({"symbol":"فولاد","inscode":None},client,{})=="456"
        async def ambiguous(query):
            return [{"inscode":"123","symbol":"فولاد"},{"inscode":"456","symbol":"فولاد"}]
        with pytest.raises(ValueError,match="uniquely"):
            await resolve({"symbol":"فولاد","inscode":None},SimpleNamespace(search=ambiguous),{})
    asyncio.run(run())


def test_aggregate_event_weighting_and_zero_trade_symbols():
    period={"name":"reference","start":"2024-01-01","end":"2024-12-31","kind":"retrospective"}
    def report(returns):
        return dict(trades=[{"net_return_percent":r} for r in returns], evaluated=len(returns),
                    signals=len(returns), skipped_count=0,eligible_days_checked=10,
                    threshold_pass_days={},excluded_days={},
                    mean_net_return_percent=sum(returns)/len(returns) if returns else None)
    symbols=[{"symbol":str(i),"status":"acquired","periods":{"reference":{"status":"observed","report":report(r)}}}
             for i,r in enumerate([[10,20],[-10],[]])]
    result=aggregate(symbols,{"periods":[period]},TODAY)["reference"]
    assert result["evaluated"]==3
    assert result["event_weighted_mean_net_return_percent"]==pytest.approx(20/3)
    assert result["equal_symbol_mean_net_return_percent"]==2.5
    assert result["symbols_with_evaluated_events"]==2


def test_full_offline_demo_has_eight_symbols_and_future_pending(tmp_path,monkeypatch):
    async def forbidden(*a,**kw):
        pytest.fail("Offline study attempted HTTP")
    monkeypatch.setattr("httpx.AsyncClient.send",forbidden)
    result=run_demo(tmp_path,TODAY,COSTS)
    assert result["source"]=="SYNTHETIC_DEMO_NOT_MARKET_HISTORY"
    assert result["status"]=="completed_retrospective_comparison"
    assert len(result["symbols"])==8
    for name in ("reference","comparison"):
        assert result["summaries"][name]["evaluated"]>0
    assert result["summaries"]["prospective"]["status"]=="not_started"
    assert result["summaries"]["prospective"]["event_weighted_mean_net_return_percent"] is None


def args_for(tmp_path,download=True):
    return SimpleNamespace(download=download,study_dir=tmp_path/"study",database=tmp_path/"history.sqlite3",
                           raw_dir=tmp_path/"raw",**COSTS)


def test_api_failure_is_partial_and_propagates_cooldown(tmp_path,monkeypatch):
    calls=[]
    def handle(request):
        calls.append(request)
        # First item has a known ID: no search request is needed.
        return httpx.Response(429,headers={"Retry-After":"3600"})
    async def no_sleep(_):
        pass
    monkeypatch.setattr("batch_study.asyncio.sleep",no_sleep)
    result=asyncio.run(run_batch(args_for(tmp_path),today=TODAY,transport=httpx.MockTransport(handle)))
    assert len(calls)==1
    assert result["status"]=="partial" and result["failed_symbols"]==8
    assert result["symbols"][1]["status"]=="blocked_by_cooldown"
    assert result["summaries"]["reference"]["event_weighted_mean_net_return_percent"] is None
    assert (tmp_path/"study"/"protocol.json").is_file()


def test_cached_mode_does_not_construct_http_client(tmp_path,monkeypatch):
    def forbidden(*a,**kw):
        pytest.fail("Cached batch constructed an HTTP client")
    monkeypatch.setattr("batch_study.HistoryClient",forbidden)
    result=asyncio.run(run_batch(args_for(tmp_path,False),today=TODAY))
    assert result["status"]=="partial"
    assert result["failed_symbols"]==8


def test_local_ack_required_before_batch_download(monkeypatch):
    from batch_study import main
    monkeypatch.setattr("sys.argv",["batch_study.py","--download"])
    with pytest.raises(SystemExit) as result:
        main()
    assert result.value.code==2


def test_complete_mock_acquisition_and_offline_repeat(tmp_path,sample,monkeypatch):
    from batch_study import PRESET
    p,c=sample
    codes={item["symbol"]:item["inscode"] or str(1000+i) for i,item in enumerate(PRESET)}
    calls=[]
    async def no_sleep(_):
        pass
    monkeypatch.setattr("batch_study.asyncio.sleep",no_sleep)
    def handle(request):
        calls.append(request)
        if "GetInstrumentSearch" in request.url.path:
            symbol=request.url.path.rsplit("/",1)[-1]
            return httpx.Response(200,json={"instrumentSearch":[{"insCode":codes[symbol],"lVal18AFC":symbol}]})
        code=request.url.path.split("/")[-2] if "ClosingPrice" in request.url.path else request.url.path.rsplit("/",1)[-1]
        if "ClosingPrice" in request.url.path:
            rows=[]
            for shift in (-364,0):
                from datetime import timedelta
                for row in p:
                    day=date.fromisoformat(row.trading_date)+timedelta(days=shift)
                    rows.append(dict(insCode=code,dEven=int(day.strftime("%Y%m%d")),priceFirst=row.open_price,
                                     priceMin=row.low_price,priceMax=row.high_price,pClosing=row.close_price,
                                     pDrCotVal=row.last_price,priceYesterday=row.previous_close,qTotTran5J=row.volume,
                                     qTotCap=row.turnover_rials,zTotTran=row.trade_count))
            return httpx.Response(200,json={"closingPriceDaily":rows})
        rows=[]
        for shift in (-364,0):
            from datetime import timedelta
            for row in c:
                day=date.fromisoformat(row.trading_date)+timedelta(days=shift)
                rows.append(dict(insCode=code,recDate=int(day.strftime("%Y%m%d")),buy_I_Count=row.real_buy_count,
                                 sell_I_Count=row.real_sell_count,buy_N_Count=row.institutional_buy_count,
                                 sell_N_Count=row.institutional_sell_count,buy_I_Volume=row.real_buy_volume,
                                 sell_I_Volume=row.real_sell_volume,buy_N_Volume=row.institutional_buy_volume,
                                 sell_N_Volume=row.institutional_sell_volume))
        return httpx.Response(200,json={"clientType":rows})
    args=args_for(tmp_path)
    result=asyncio.run(run_batch(args,today=TODAY,transport=httpx.MockTransport(handle)))
    assert result["status"]=="completed_retrospective_comparison"
    assert result["failed_symbols"]==0
    assert len(calls)==23  # Seven exact searches plus two history requests per symbol.
    assert all(r.url.host=="cdn.tsetmc.com" for r in calls)
    assert all(s["coverage"]["traded_days_missing_clients"]==[] for s in result["symbols"])
    assert (args.study_dir/"protocol.json").is_file()
    def forbidden(*a,**kw):
        pytest.fail("Offline repeat constructed HTTP client")
    monkeypatch.setattr("batch_study.HistoryClient",forbidden)
    repeat=asyncio.run(run_batch(args_for(tmp_path,False),today=TODAY))
    assert repeat["summaries"]==result["summaries"]
    assert repeat["protocol_sha256"]==result["protocol_sha256"]


def test_changed_strategy_code_refuses_same_protocol(tmp_path,monkeypatch):
    ensure_protocol(tmp_path/"study",TODAY,COSTS)
    fake_root=tmp_path/"code"
    fake_root.mkdir()
    (fake_root/"daily_backtest.py").write_text("# changed implementation")
    monkeypatch.setattr("batch_study.ROOT",fake_root)
    with pytest.raises(ValueError,match="implementation changed"):
        ensure_protocol(tmp_path/"study",TODAY,COSTS)
