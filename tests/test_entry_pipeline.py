"""Offline entry-quality integration and clock/legacy regressions."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import sqlite3

import pytest

from alert import _message,_entry_summary
from analyzer import Analyzer
from config import Settings
from database import Database
from demo import demo_snapshot

AT=datetime(2026,11,4,7,tzinfo=timezone.utc)


def context():
    return dict(asof='2026-11-04',price_status='ready',numeric_status='ok',
                average_turnover_30d=1_000_000_000_000,window_status={'volume_30':'ready'})


def batch(analyzer,*,history=True,ask_volume=100_000):
    result=None
    for tick in range(22):
        at=AT-timedelta(seconds=(21-tick)*30)
        raw=demo_snapshot(at,tick)
        stocks=[replace(s,daily_context=context() if history else None,best_ask_volume=ask_volume) for s in raw.stocks]
        result=analyzer.analyze(replace(raw,stocks=stocks),now=at)
    return result


def test_entry_is_independent_and_persisted_in_initial_and_lifecycle_evidence(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'test.db')
    complete=batch(Analyzer(settings))
    partial=batch(Analyzer(settings),history=False)
    assert [(s.inscode,s.smart_score,s.eligible) for s in complete.stocks]==[(s.inscode,s.smart_score,s.eligible) for s in partial.stocks]
    db=Database(settings)
    try:
        signals=db.persist(complete,source='demo',assessment_at=AT)
        assert len(signals)==3
        for signal in signals:
            entry=json.loads(signal['entry_quality_json'])
            assert entry['status']=='ready' and entry['entry_score']>90
            assert entry['coverage_weight']==100 and entry['limits_passed'] is True
            assert entry['reference_order_tomans']==100_000_000
        assert all(json.loads(s.entry_quality_json)['entry_score'] is None for s in partial.stocks)
        events=db.signal_events()
        assert len(events)==3
        assert all(json.loads(json.loads(e['evidence_json'])['entry_quality_json'])['entry_score']>90 for e in events)
        frozen=db.read_table('buy_signals')[0]['entry_quality_json']
        complete.stocks[0].entry_quality_json='{}'
        assert db.read_table('buy_signals')[0]['entry_quality_json']==frozen
        assert 'Entry quality (separate):' in _message(signals[0])
        assert 'reference order 100,000,000 tomans' in _entry_summary(signals[0])
    finally:db.close()


def test_reference_order_size_changes_entry_liquidity_not_money_signal():
    small=batch(Analyzer(replace(Settings(),entry_order_tomans=10_000_000)))
    large=batch(Analyzer(replace(Settings(),entry_order_tomans=200_000_000)))
    for a,b in zip(small.stocks,large.stocks):
        assert a.smart_score==b.smart_score and a.eligible==b.eligible
        small_entry=json.loads(a.entry_quality_json);large_entry=json.loads(b.entry_quality_json)
        assert small_entry['entry_score']>large_entry['entry_score']
        assert small_entry['limits_passed'] is True
        assert large_entry['status']=='caution' and large_entry['limits_passed'] is False


def test_symbol_age_allowances_do_not_accumulate_into_a_false_complete_score():
    analyzer=Analyzer(Settings())
    ready=batch(analyzer)
    assert json.loads(ready.stocks[0].entry_quality_json)['entry_score'] is not None
    # Batch90secfresh +symbol90secbehindbatch could otherwise allow180sec-oldinput.
    snap=demo_snapshot(AT+timedelta(seconds=30),22)
    stocks=[replace(s,daily_context=context(),source_timestamp=(AT-timedelta(seconds=30)).isoformat()) for s in snap.stocks]
    delayed=analyzer.analyze(replace(snap,stocks=stocks),now=AT+timedelta(seconds=110))
    for metric in delayed.stocks:
        entry=json.loads(metric.entry_quality_json)
        assert entry['source_age_seconds']==140
        assert entry['entry_score'] is None and entry['limits_passed'] is None
        assert 'stale_symbol_data' in entry['reasons']


def test_legacy_snapshot_without_individual_clock_does_not_get_complete_entry_score():
    analyzer=Analyzer(Settings())
    batch(analyzer)
    snap=demo_snapshot(AT+timedelta(seconds=30),22)
    stocks=[replace(s,daily_context=context(),source_timestamp=None) for s in snap.stocks]
    result=analyzer.analyze(replace(snap,stocks=stocks),now=snap.timestamp)
    assert all(json.loads(s.entry_quality_json)['status']=='unavailable' for s in result.stocks)
    assert all(json.loads(s.entry_quality_json)['entry_score'] is None for s in result.stocks)


def test_migration_keeps_old_rows_unassessed(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'old.db')
    db=Database(settings)
    db.persist(batch(Analyzer(settings)))
    db.close()
    with sqlite3.connect(settings.database_path) as conn:
        for table in ('stock_metric_logs','buy_signals'):
            conn.execute(f'ALTER TABLE {table} DROP COLUMN entry_quality_json')
    db=Database(settings)
    try:
        assert len(db.read_table('buy_signals'))==3
        assert all(s['entry_quality_json'] is None for s in db.read_table('buy_signals'))
        assert len(db.read_table('stock_metric_logs'))==4
    finally:db.close()


@pytest.mark.parametrize('kwargs',[
    dict(entry_order_tomans=0),dict(entry_order_tomans=True),dict(entry_spread_max_bps=float('nan')),
    dict(entry_daily_participation_max=1.01),dict(entry_window_participation_max=-1),dict(entry_vwap_max_premium_percent=101)])
def test_entry_settings_reject_invalid_budgets_and_bounds(kwargs):
    with pytest.raises(ValueError):Settings(**kwargs)


def test_entry_reference_budget_environment_parsing(monkeypatch):
    monkeypatch.setenv('TSE_ENTRY_ORDER_TOMANS','20000000')
    settings=Settings.from_env()
    assert settings.entry_order_tomans==20_000_000


def test_malformed_entry_alert_context_does_not_break_existing_alerts():
    assert 'unavailable' in _entry_summary(dict(entry_quality_json='{bad'))
    assert 'unavailable' in _entry_summary(dict(evidence_json='[]'))
