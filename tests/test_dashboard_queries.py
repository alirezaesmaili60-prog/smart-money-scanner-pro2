"""Bounded dashboard reads preserve whole current batches and terminal waves."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import event, insert

from config import Settings, TEHRAN
from database import Database, StockMetricLog, SectorSnapshot, BuySignal, SignalState


AT = datetime(2026, 11, 7, 7, tzinfo=timezone.utc)
DAY = AT.date().isoformat()


def metric(at=AT, code="1"):
    return SimpleNamespace(timestamp=at, inscode=code, symbol="نماد" + code,
        sector_code="27", sector_name="نمونه", last_price=10000., buyer_power=3.,
        per_capita_buy=60e6, volume_ratio=2., net_real_inflow=5e9, smart_score=88.,
        net_real_volume=5e6, inflow_5m=1e9, inflow_10m=2e9, change_percent=1.,
        queue_status="clear", quality="ok", eligible=True, reason="all_thresholds_passed",
        level_one_confirmation="confirmed", level_one_reasons="supported")


def signal(code, signal_id, *, at=AT, wave=1):
    values = Database._values(metric(at, code), BuySignal)
    values.update(id=signal_id, trigger_price=10000., rules_version="test", wave=wave,
                  entry_status="candidate", alert_status="disabled")
    return values


def state(code, signal_id, *, at=AT, value="confirmed", source="live"):
    return dict(signal_id=signal_id, timestamp=at, state_timestamp=at, last_observed_at=at,
        trading_day=at.astimezone(TEHRAN).date().isoformat(),
        source=source, symbol="نماد" + code, inscode=code, sector_code="27", state=value,
        reason="test", trigger_price=10000., level_one_confirmation="confirmed",
        evidence_json='{"large_payload":"' + 'x' * 1000 + '"}')


@pytest.fixture
def database(tmp_path):
    db = Database(replace(Settings(), database_path=tmp_path/'dashboard.db'))
    try:yield db
    finally:db.close()


def test_latest_snapshot_filters_history_in_sql_without_truncating_current_batch(database):
    old = AT - timedelta(minutes=1)
    template = Database._values(metric(), StockMetricLog)
    with database.engine.begin() as connection:
        connection.execute(insert(StockMetricLog), [dict(template, timestamp=old, inscode=str(i)) for i in range(50)])
        connection.execute(insert(StockMetricLog), [dict(template, inscode=str(i)) for i in range(10005)])
    rows = database.latest_snapshot('stock_metric_logs')
    assert len(rows) == 10005 and {r['timestamp'] for r in rows} == {AT}
    assert {r['inscode'] for r in rows} == {str(i) for i in range(10005)}
    assert all(r['timestamp'].tzinfo is not None for r in rows)


def test_sector_snapshot_whitelist_and_empty_sources(database):
    assert database.latest_snapshot('stock_metric_logs') == []
    assert database.latest_snapshot('sector_snapshots') == []
    for name in ('buy_signals', 'signal_states', 'sqlite_master', 'sector_snapshots;DROP TABLE buy_signals'):
        with pytest.raises(ValueError):database.latest_snapshot(name)
    with database.engine.begin() as connection:
        connection.execute(insert(SectorSnapshot), [
            dict(timestamp=AT-timedelta(seconds=30), trading_day=DAY, sector_code='1', sector_name='old'),
            dict(timestamp=AT, trading_day=DAY, sector_code='2', sector_name='current')])
    rows = database.latest_snapshot('sector_snapshots')
    assert len(rows) == 1 and rows[0]['sector_code'] == '2'


def test_management_guards_ignore_large_old_history_and_never_reassure_from_old_wave(database):
    yesterday = AT - timedelta(days=1)
    historical = [signal(str(i), i, at=yesterday) for i in range(1, 1201)]
    historical_states = [state(str(i), i, at=yesterday) for i in range(1, 1201)]
    # The older confirmed state is updated later than the terminal newer wave.
    current = [signal('2000', 2001), signal('2000', 2002, wave=2),
               signal('3000', 3001), signal('4000', 4001), signal('4000', 4002, wave=2)]
    current_states = [state('2000', 2001, at=AT+timedelta(seconds=5)),
                      state('2000', 2002, value='invalidated'),
                      state('3000', 3001, source='demo'), state('4000', 4001)]
    with database.engine.begin() as connection:
        connection.execute(insert(BuySignal), historical + current)
        connection.execute(insert(SignalState), historical_states + current_states)
    queried = []
    def record(_connection, _cursor, statement, _params, _context, _many):queried.append(statement)
    event.listen(database.engine, 'before_cursor_execute', record)
    try:rows = database.management_signal_states(DAY)
    finally:event.remove(database.engine, 'before_cursor_execute', record)
    by_code = {row['inscode']: row for row in rows}
    assert set(by_code) == {'2000', '3000'}  # Latest signal without a state cannot revive older wave.
    assert by_code['2000']['signal_id'] == 2002 and by_code['2000']['state'] == 'invalidated'
    assert by_code['3000']['source'] == 'demo'  # Provenance remains for caller to reject.
    keys = {'inscode', 'signal_id', 'timestamp', 'last_observed_at', 'trading_day',
            'source', 'state', 'level_one_confirmation'}
    assert all(set(row) == keys for row in rows)
    assert all('evidence_json' not in sql for sql in queried)
    assert database.management_signal_states('2020-01-01') == []
    for value in (None, 'bad', '2026-11-07 OR 1=1'):
        with pytest.raises(ValueError):database.management_signal_states(value)


def test_observation_summary_separates_recent_data_from_old_immutable_issuance(database):
    empty = database.observation_summary(AT)
    assert empty == dict(latest_stock_timestamp=None, last_signal_timestamp=None, signals_today=0)
    old = AT - timedelta(days=3)
    with database.engine.begin() as connection:
        connection.execute(insert(StockMetricLog), Database._values(metric(AT), StockMetricLog))
        connection.execute(insert(BuySignal), signal('1', 1, at=old))
    summary = database.observation_summary(AT)
    assert summary['latest_stock_timestamp'] == AT
    assert summary['last_signal_timestamp'] == old
    assert summary['signals_today'] == 0
    assert len(database.read_table('buy_signals')) == 1  # Summary never mutates issuance.


def test_summary_counts_tehran_day_and_uses_sql_aggregates(database):
    # Both events share the UTC date; Tehran midnight falls between them.
    before = datetime(2026, 11, 7, 20, 29, tzinfo=timezone.utc)
    after = before + timedelta(minutes=2)
    with database.engine.begin() as connection:
        connection.execute(insert(BuySignal), [signal('1', 1, at=before), signal('2', 2, at=after)])
    calls = []
    def record(_connection, _cursor, statement, _params, _context, _many):calls.append(statement)
    event.listen(database.engine, 'before_cursor_execute', record)
    try:summary = database.observation_summary(after)
    finally:event.remove(database.engine, 'before_cursor_execute', record)
    assert summary['signals_today'] == 1 and summary['last_signal_timestamp'] == after
    assert summary['latest_stock_timestamp'] is None
    assert len(calls) == 1 and 'count(' in calls[0].lower() and 'max(' in calls[0].lower()
    assert database.observation_summary(before)['signals_today'] == 1
    with pytest.raises(ValueError):database.observation_summary(after.replace(tzinfo=None))
