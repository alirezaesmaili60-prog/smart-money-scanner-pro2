from dataclasses import replace
from datetime import timedelta
import json

import pytest

from config import Settings
from demo import demo_snapshot
from opportunity_helpers import AT
from recording import append_snapshot
from strategy_comparison import compare_recording,outcomes,main


def recording(tmp_path,ticks=91):
    for tick in range(ticks):
        at=AT+timedelta(seconds=30*tick)
        raw=demo_snapshot(at,tick);stocks=[]
        for n,stock in enumerate(raw.stocks):
            price=stock.last_price*1.01
            stocks.append(replace(stock,inscode=str(n+1),last_price=price,
                best_bid_price=price,best_ask_price=price+1,turnover_rials=stock.total_volume*price,
                real_buy_count=10000,real_sell_count=20000,history_status='ready',history_sessions=30,
                history_last_session=(AT-timedelta(days=1)).date().isoformat(),average_volume_30d=1_000_000,
                daily_context=dict(asof=AT.date().isoformat(),price_status='ready',numeric_status='ok',
                    average_turnover_30d=3_000_000_000,window_status={'volume_30':'ready'})))
        # Synthetic fixtures carrying the live adapter contract, never actual API data.
        path=append_snapshot(tmp_path,replace(raw,stocks=stocks,source='live'),recorded_at=at)
    return path


def test_frozen_old_new_replay_has_later_entries_costs_and_no_network_or_input_mutation(tmp_path,monkeypatch):
    async def forbidden(*a,**k):raise AssertionError('Comparison attempted network')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    path=recording(tmp_path);before=path.read_bytes()
    report=compare_recording(path)
    assert path.read_bytes()==before
    assert report['snapshots']==91 and report['cohort_counts']['new_flow']==4
    assert report['cohort_counts'].get('legacy_initial',0)==0  # Fixed per-capita gate fails.
    assert report['cohort_counts'].get('legacy_strict',0)==0
    evaluated=[row for row in report['results'] if row['status']=='evaluated']
    assert evaluated and all(row['entry_at']>row['timestamp'] for row in evaluated)
    assert all(row['net_return_percent']<0 for row in evaluated)  # Flat price still pays costs.
    assert all(row['observed_drawdown_percent']==0 for row in evaluated)
    assert len(report['summaries'])==8
    assert next(row for row in report['summaries'] if row['cohort']=='legacy_strict')['mean_net_return_percent'] is None
    assert report['rules']['fingerprint'] and report['input_sha256']
    json.dumps(report,allow_nan=False)


def test_bad_first_later_quote_is_not_skipped_to_select_an_optimistic_fill():
    event=dict(cohort='new_flow',inscode='1',timestamp=AT.isoformat())
    quotes={'1':[dict(at=AT+timedelta(seconds=30),price=100,valid=False),
                 dict(at=AT+timedelta(seconds=60),price=101,valid=True)]}
    rows=outcomes([event],quotes,as_of=AT+timedelta(hours=1),settings=Settings())
    assert all(row['status']=='skipped' and row['reason']=='first_later_quote_invalid_or_gap' for row in rows)
    assert all(row['net_return_percent'] is None for row in rows)


def test_insufficient_future_is_pending_and_costs_are_validated():
    event=dict(cohort='new_flow',inscode='1',timestamp=AT.isoformat())
    quotes={'1':[dict(at=AT+timedelta(seconds=30),price=100,valid=True)]}
    rows=outcomes([event],quotes,as_of=AT+timedelta(seconds=30),settings=Settings())
    assert all(row['status']=='pending' for row in rows)
    with pytest.raises(ValueError):outcomes([],{},as_of=AT,settings=Settings(),buy_cost_bps=float('nan'))


def test_report_file_is_not_overwritten_and_partial_input_fails(tmp_path):
    path=recording(tmp_path,ticks=1)
    output=tmp_path/'report.json';output.write_text('keep')
    with pytest.raises(SystemExit):main(['--input',str(path),'--output-report',str(output)])
    assert output.read_text()=='keep'
    with path.open('a') as f:f.write('{truncated')
    with pytest.raises(ValueError):compare_recording(path)
