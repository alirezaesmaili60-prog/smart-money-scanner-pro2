from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
import math

import pytest

from config import Settings, TEHRAN
from demo import demo_snapshot
from intraday_volume import IntradayVolume


def at(day, hour=10, minute=0, second=0):
    return datetime.combine(day, datetime.min.time(), TEHRAN).replace(hour=hour, minute=minute, second=second).astimezone(timezone.utc)


def settings(tmp_path, minimum=2, lookback=20, tolerance=75):
    base=replace(Settings(), database_path=tmp_path/'test.db',trading_weekdays='0,1,2,3,4,5,6')
    values={field:getattr(base,field) for field in base.__dataclass_fields__}
    values.update(same_time_min_sessions=minimum,same_time_lookback_sessions=lookback,same_time_tolerance_seconds=tolerance)
    # Keep the validated trading-session method bound to its real Settings.
    values['in_trading_session']=base.in_trading_session
    return SimpleNamespace(**values)


def snap(timestamp, volume, *, source='live', code='1'):
    sample=demo_snapshot(timestamp,21)
    original=sample.stocks[0]
    stock=replace(original,inscode=code,source_timestamp=timestamp.isoformat(),shares_outstanding=1000000,
                  total_volume=volume,real_buy_volume=volume*.7,
                  real_sell_volume=volume*.6,instrument_type='equity')
    if hasattr(stock,'institutional_buy_volume'):
        stock=replace(stock,institutional_buy_volume=volume*.3,institutional_sell_volume=volume*.4)
    return replace(sample,timestamp=timestamp,market_received_at=timestamp,clients_received_at=timestamp,
                   stocks=[stock],source=source)


def apply(service, clock, day, volume, **kwargs):
    clock[0]=at(day,**kwargs)
    return service.apply(snap(clock[0],volume)).stocks[0].same_time_context


def test_same_clock_prior_sessions_restart_and_no_current_day_leak(tmp_path):
    config=settings(tmp_path)
    clock=[at(date(2026,11,1))]
    service=IntradayVolume(config,clock=lambda:clock[0])
    try:
        assert apply(service,clock,date(2026,11,1),100)['same_time_status']=='insufficient_history'
        assert apply(service,clock,date(2026,11,2),200)['same_time_status']=='insufficient_history'
    finally:service.close()
    service=IntradayVolume(config,clock=lambda:clock[0])
    try:
        result=apply(service,clock,date(2026,11,3),450)
        assert result['same_time_average_volume']==150
        assert result['same_time_rvol']==3
        assert result['same_time_samples']==2 and result['same_time_confirmation']=='supported'
        assert result['same_time_baseline_dates']==['2026-11-02','2026-11-01']
        later=apply(service,clock,date(2026,11,3),600,second=30)
        assert later['same_time_average_volume']==150  # today's450 is never a baseline
        assert later['same_time_rvol']==4
    finally:service.close()


def test_uses_only_at_or_before_clock_with_bounded_gap(tmp_path):
    clock=[None];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        apply(service,clock,date(2026,11,1),100,minute=0,second=30)
        early=apply(service,clock,date(2026,11,2),300)
        assert early['same_time_status']=='insufficient_history'  # never use 10:00:30 at10:00
        assert early['same_time_missing_sessions']==1
        far=apply(service,clock,date(2026,11,3),500,minute=3)
        assert far['same_time_rvol'] is None  # no carry-forward across >75seconds
        assert far['same_time_missing_sessions']==2
    finally:service.close()


def test_zero_and_missing_sessions_reported_without_fake_baselines(tmp_path):
    clock=[None];service=IntradayVolume(settings(tmp_path),clock=lambda:clock[0])
    try:
        apply(service,clock,date(2026,11,1),0)
        apply(service,clock,date(2026,11,2),100,hour=11)
        result=apply(service,clock,date(2026,11,3),200)
        assert result['same_time_zero_sessions']==1
        assert result['same_time_missing_sessions']==1
        assert result['same_time_average_volume'] is None and result['same_time_samples']==0
    finally:service.close()


def test_counter_reset_invalidates_earlier_samples_and_survives_restart(tmp_path):
    clock=[None];config=settings(tmp_path,minimum=1)
    service=IntradayVolume(config,clock=lambda:clock[0])
    try:
        apply(service,clock,date(2026,11,1),500)
        reset=apply(service,clock,date(2026,11,1),10,second=30)
        assert reset['same_time_status']=='counter_reset'
    finally:service.close()
    service=IntradayVolume(config,clock=lambda:clock[0])
    try:
        reset_again=apply(service,clock,date(2026,11,1),600,minute=1)
        assert reset_again['same_time_status']=='counter_reset'
        result=apply(service,clock,date(2026,11,2),1000)
        assert result['same_time_invalid_sessions']==1
        assert result['same_time_rvol'] is None
    finally:service.close()


def test_live_and_demo_are_isolated_and_duplicate_does_not_replace_volume(tmp_path):
    clock=[at(date(2026,11,1))];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        sample=snap(clock[0],100,source='demo')
        service.apply(sample)
        duplicate=service.apply(snap(clock[0],1000,source='demo')).stocks[0].same_time_context
        assert duplicate['same_time_status']=='duplicate'
        clock[0]=at(date(2026,11,2))
        live=service.apply(snap(clock[0],1000,source='live')).stocks[0].same_time_context
        assert live['same_time_rvol'] is None
        demo=service.apply(snap(clock[0],1000,source='demo')).stocks[0].same_time_context
        assert demo['same_time_rvol']==10
    finally:service.close()


def test_invalid_stale_and_inconsistent_snapshots_are_not_recorded(tmp_path):
    clock=[at(date(2026,11,1))];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        sample=snap(clock[0]-timedelta(minutes=5),100)
        assert service.apply(sample).stocks[0].same_time_context['same_time_status']=='invalid_snapshot'
        sample=snap(clock[0],100)
        bad=replace(sample,stocks=[replace(sample.stocks[0],real_buy_volume=200)])
        assert service.apply(bad).stocks[0].same_time_context['same_time_status']=='invalid_stock'
        bad=replace(sample,stocks=[replace(sample.stocks[0],total_volume=float('nan'))])
        assert service.apply(bad).stocks[0].same_time_context['same_time_status']=='invalid_stock'
        count=service.connection.execute('SELECT count(*) FROM volume_samples').fetchone()[0]
        assert count==0
    finally:service.close()


def test_provider_business_clock_is_restored_for_clock_matching(tmp_path):
    clock=[at(date(2026,11,1))];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        sample=snap(clock[0],100)
        info=dict(mode='provider',received_at=clock[0].isoformat(),reference_at=(clock[0]+timedelta(seconds=60)).isoformat())
        result=service.apply(replace(sample,clock_info=info)).stocks[0].same_time_context
        assert result['same_time_clock']=='10:01:00'
        clock[0]=at(date(2026,11,2),minute=1)
        result=service.apply(snap(clock[0],300)).stocks[0].same_time_context
        assert result['same_time_rvol']==3
    finally:service.close()


def test_outside_session_and_out_of_order_points_do_not_pollute_history(tmp_path):
    clock=[at(date(2026,11,1),hour=13)];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        outside=service.apply(snap(clock[0],500)).stocks[0].same_time_context
        assert outside['same_time_status']=='outside_session'
        apply(service,clock,date(2026,11,1),100,minute=1)
        backward=apply(service,clock,date(2026,11,1),1000)
        assert backward['same_time_status']=='out_of_order'
        result=apply(service,clock,date(2026,11,2),200,minute=1)
        assert result['same_time_average_volume']==100
    finally:service.close()


def test_future_session_is_never_a_baseline_and_histories_are_cached_per_day(tmp_path):
    clock=[None];service=IntradayVolume(settings(tmp_path,minimum=2),clock=lambda:clock[0])
    try:
        apply(service,clock,date(2026,11,1),100)
        apply(service,clock,date(2026,11,2),200)
        apply(service,clock,date(2026,11,4),100000)
        result=apply(service,clock,date(2026,11,3),450)
        assert result['same_time_rvol']==3
        assert '2026-11-04' not in result['same_time_baseline_dates']
        statements=[]
        service.connection.set_trace_callback(statements.append)
        later=apply(service,clock,date(2026,11,3),600,second=30)
        assert later['same_time_rvol']==4
        assert not any(s.lstrip().upper().startswith('SELECT') for s in statements)
    finally:service.close()


def test_duplicate_codes_and_invalid_clock_descriptor_are_not_recorded(tmp_path):
    clock=[at(date(2026,11,1))];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        sample=snap(clock[0],100)
        duplicate=replace(sample,stocks=[sample.stocks[0],sample.stocks[0]])
        result=service.apply(duplicate)
        assert all(s.same_time_context['same_time_status']=='invalid_stock' for s in result.stocks)
        invalid=service.apply(replace(sample,clock_info={'mode':'provider','reference_at':'bad'}))
        assert invalid.stocks[0].same_time_context['same_time_status']=='invalid_snapshot'
        assert service.connection.execute('SELECT count(*) FROM volume_samples').fetchone()[0]==0
    finally:service.close()


def test_symbol_source_clock_used_instead_of_newest_market_row(tmp_path):
    clock=[at(date(2026,11,1),minute=0,second=10)]
    service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        service.apply(snap(clock[0],100))
        clock[0]=at(date(2026,11,2),minute=1)
        market=snap(clock[0],300)
        exact=replace(market.stocks[0],source_timestamp=at(date(2026,11,2),second=10).isoformat())
        result=service.apply(replace(market,stocks=[exact])).stocks[0].same_time_context
        assert result['same_time_clock']=='10:00:10'
        assert result['same_time_clock_basis']=='symbol_source'
        assert result['same_time_clock_uncertainty_seconds']==0
        assert result['same_time_rvol']==3
    finally:service.close()


def test_snapshot_fallback_is_explicit_and_never_confirms_same_clock_volume(tmp_path):
    clock=[None];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        apply(service,clock,date(2026,11,1),100)
        clock[0]=at(date(2026,11,2))
        sample=snap(clock[0],300)
        fallback=replace(sample,stocks=[replace(sample.stocks[0],source_timestamp=None)])
        result=service.apply(fallback).stocks[0].same_time_context
        assert result['same_time_clock_basis']=='snapshot_fallback'
        assert result['same_time_clock_uncertainty_seconds']==90
        assert result['same_time_status']=='approximate_clock'
        assert result['same_time_rvol']==3  # estimate remains available, never confirmed
        assert result['same_time_confirmation']=='unavailable'
        clock[0]=at(date(2026,11,3))
        next_day=service.apply(snap(clock[0],600)).stocks[0].same_time_context
        assert next_day['same_time_samples']==1
        assert next_day['same_time_approximate_sessions']==1
        assert next_day['same_time_average_volume']==100
    finally:service.close()


def test_stale_or_naive_symbol_clock_is_rejected(tmp_path):
    clock=[at(date(2026,11,1))];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        for value in ('2026-11-01T10:00:00',(clock[0]-timedelta(minutes=5)).isoformat(),'bad'):
            sample=snap(clock[0],100)
            sample=replace(sample,stocks=[replace(sample.stocks[0],source_timestamp=value)])
            result=service.apply(sample).stocks[0].same_time_context
            assert result['same_time_status']=='invalid_symbol_clock'
        assert service.connection.execute('SELECT count(*) FROM volume_samples').fetchone()[0]==0
    finally:service.close()


def test_known_share_capital_changes_exclude_prior_sessions_without_adjustment(tmp_path):
    clock=[None];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        apply(service,clock,date(2026,11,1),100)
        clock[0]=at(date(2026,11,2))
        sample=snap(clock[0],300)
        sample=replace(sample,stocks=[replace(sample.stocks[0],shares_outstanding=2000000)])
        result=service.apply(sample).stocks[0].same_time_context
        assert result['same_time_capital_break_sessions']==1
        assert result['same_time_invalid_sessions']==1
        assert result['same_time_rvol'] is None
    finally:service.close()


def test_legacy_sidecar_migrates_unknown_clocks_without_fabricating_precision(tmp_path):
    import sqlite3
    path=(tmp_path/'test.db').with_suffix('.intraday.sqlite3')
    with sqlite3.connect(path) as conn:
        conn.executescript('''
            CREATE TABLE volume_sessions(source TEXT,inscode TEXT,day TEXT,valid INTEGER,last_second INTEGER,last_volume REAL,PRIMARY KEY(source,inscode,day));
            CREATE TABLE volume_samples(source TEXT,inscode TEXT,day TEXT,second INTEGER,volume REAL,PRIMARY KEY(source,inscode,day,second));
            INSERT INTO volume_sessions VALUES('live','1','2026-11-01',1,36000,100);
            INSERT INTO volume_samples VALUES('live','1','2026-11-01',36000,100);
        ''')
    clock=[None];service=IntradayVolume(settings(tmp_path,minimum=1),clock=lambda:clock[0])
    try:
        result=apply(service,clock,date(2026,11,2),300)
        assert result['same_time_approximate_sessions']==1
        assert result['same_time_rvol'] is None
        assert result['same_time_confirmation']=='unavailable'
    finally:service.close()
