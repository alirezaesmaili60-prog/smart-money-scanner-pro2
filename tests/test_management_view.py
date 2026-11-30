"""Consolidated buy evidence: no future/old/terminal signals or network access."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from config import Settings
from management_view import management_candidates, COLUMNS

AT = datetime(2026, 11, 4, 7, tzinfo=timezone.utc)


def row(code='1', **changes):
    values = dict(inscode=code, symbol='نماد' + code, sector_code='27', sector_name='فلزات',
                  timestamp=AT, last_price=10_000., buyer_power=3., per_capita_buy=60e6,
                  volume_ratio=2., volume_ratio_30d=2.4, net_real_inflow=5e9,
                  smart_score=88., net_real_volume=5e6, inflow_5m=1e9, inflow_10m=2e9,
                  change_percent=1., queue_status='clear', quality='ok', eligible=1,
                  reason='top_positive_sector;all_thresholds_passed', level_one_confirmation='confirmed',
                  level_one_reasons='live_continuity;positive_multiday;same_time_volume',
                  signal_confirmation='supported', transfer_risk='not_flagged')
    values.update({'entry.status': 'ready', 'entry.limits_passed': True,
                   'entry.coverage_weight': 100, 'entry.entry_score': 89., 'entry.asof': AT.isoformat(),
                   'entry.reference_order_tomans': 1e8, 'entry.vwap_rials': 9950.,
                   'entry.spread_bps': 20., 'entry.vwap_deviation_percent': .5,
                   'same_time.same_time_rvol': 2.2, 'daily.net_real_inflow_5d': 8e9})
    values.update(changes)
    return values


def state(code='1', **changes):
    values = dict(inscode=code, signal_id=int(code), timestamp=AT, last_observed_at=AT,
                  trading_day=AT.date().isoformat(), source='live', state='confirmed',
                  level_one_confirmation='confirmed')
    values.update(changes)
    return values


def status(**changes):
    return dict(dict(source='live', state='running', last_snapshot=AT.isoformat(), error=None), **changes)


def study(rows=None, states=None, engine=None, now=AT):
    return management_candidates(pd.DataFrame(rows if rows is not None else [row()]),
        states if states is not None else [state()], engine or status(), Settings(), now=now)


def test_intersection_uses_current_evidence_no_new_score_or_volume_cutoff():
    current = row(smart_score=32., signal_confirmation='weak_volume', volume_ratio_30d=1.2,
                  **{'entry.entry_score': 20.})
    before = deepcopy(current)
    result = study([current])
    assert result['blocker'] is None and list(result['rows']['inscode']) == ['1']
    assert result['counts'] == dict(checked=1, eligible=1, level_one=1, entry_ready=1, current=1)
    assert current == before
    assert result['rows'].iloc[0]['management_group_code'] == 'flow'


@pytest.mark.parametrize('changes', [
    {'eligible': 0}, {'eligible': 'true'}, {'quality': 'partial'},
    {'level_one_confirmation': 'insufficient_data'}, {'level_one_confirmation': None},
    {'entry.status': 'partial'}, {'entry.status': 'caution'}, {'entry.status': 'blocked'},
    {'entry.limits_passed': False}, {'entry.limits_passed': None},
    {'entry.coverage_weight': 99}, {'entry.entry_score': None},
    {'entry.entry_score': float('nan')}, {'entry.entry_score': float('inf')},
    {'entry.asof': (AT - timedelta(seconds=91)).isoformat()},
    {'entry.asof': (AT + timedelta(seconds=16)).isoformat()},
    {'entry.asof': AT.replace(tzinfo=None).isoformat()}, {'entry.asof': 'bad'},
])
def test_incomplete_weak_or_stale_evidence_is_never_promoted(changes):
    assert study([row(**changes)])['rows'].empty


@pytest.mark.parametrize('changes', [
    {'source': 'demo'}, {'source': 'unknown'}, {'state': 'stopped'}, {'state': 'error'},
    {'state': 'outside_hours'}, {'error': 'failed poll'}, {'last_snapshot': None},
    {'last_snapshot': (AT - timedelta(seconds=91)).isoformat()},
])
def test_engine_source_and_freshness_are_required(changes):
    engine = status(); engine.update(changes)
    result = study(engine=engine)
    assert result['blocker'] and result['rows'].empty


def test_outside_session_and_batch_mismatch_cannot_be_current():
    later = AT + timedelta(hours=3)
    result = study([row(timestamp=later, **{'entry.asof': later.isoformat()})],
                   engine=dict(source='live', state='running', last_snapshot=later.isoformat()), now=later)
    assert 'خارج از ساعت' in result['blocker'] and result['rows'].empty
    assert study([row(timestamp=AT - timedelta(seconds=1))])['rows'].empty
    friday = AT + timedelta(days=2)
    assert study(engine=dict(source='live', state='running', last_snapshot=friday.isoformat()), now=friday)['rows'].empty


@pytest.mark.parametrize('changes', [
    {'state': 'weakened'}, {'state': 'invalidated'}, {'state': 'expired'},
    {'source': 'demo'}, {'level_one_confirmation': 'unavailable'},
    {'last_observed_at': AT - timedelta(seconds=1)},
    {'timestamp': AT + timedelta(seconds=16)}, {'trading_day': '2026-11-03'},
])
def test_lifecycle_must_confirm_this_exact_batch(changes):
    assert study(states=[state(**changes)])['rows'].empty


def test_newest_wave_wins_even_if_older_wave_was_updated_later():
    old = state(signal_id=1, timestamp=AT + timedelta(seconds=5))
    new = state(signal_id=2, state='invalidated')
    assert study(states=[old, new])['rows'].empty
    assert study(states=[new, old])['rows'].empty
    assert study(states=[])['rows'].empty


def test_older_stock_batches_do_not_fill_in_missing_or_newly_failed_symbols():
    old = row('2', timestamp=AT - timedelta(seconds=30))
    current = row('1', eligible=0)
    assert study([old, current], [state('1'), state('2')])['rows'].empty


@pytest.mark.parametrize('pattern,confirmation', [
    ('breakout_observed', 'live_provisional'),
    ('breakout_confirmed', 'completed_daily_close_and_last'),
    ('breakout_retest', 'completed_daily_close_and_last'),
])
def test_breakout_groups_are_extra_fresh_live_evidence(pattern, confirmation):
    current = row(**{'accumulation.state': pattern, 'accumulation.status': 'ready',
        'accumulation.asof': AT.isoformat(), 'accumulation.history_asof': AT.date().isoformat(),
        'accumulation.confirmation': confirmation})
    assert study([current])['rows'].iloc[0]['management_group_code'] == pattern
    for changes in ({'accumulation.scope': 'historical_only_no_live_entry'},
                    {'accumulation.asof': (AT - timedelta(days=1)).isoformat()},
                    {'accumulation.confirmation': 'historical_analysis_only'}):
        assert study([dict(current, **changes)])['rows'].iloc[0]['management_group_code'] == 'flow'
    # A qualified accumulation report alone can never substitute missing live confirmation.
    assert study([dict(current, level_one_confirmation='insufficient_data')])['rows'].empty


def seed(settings):
    from database import Database
    metrics = []
    for code, sector in (('1', 'فلزات'), ('2', 'شیمیایی')):
        values = row(code, sector_name=sector)
        for raw, prefix in (('essential_json', 'essential'), ('daily_context_json', 'daily'),
                            ('same_time_json', 'same_time'), ('entry_quality_json', 'entry')):
            context = {key[len(prefix)+1:]: value for key, value in values.items() if key.startswith(prefix + '.')}
            if prefix == 'daily':context.update(multiday_confirmation='supported', status='ready')
            if prefix == 'same_time':context.update(same_time_confirmation='supported', same_time_status='ready')
            values[raw] = json.dumps(context)
        if code == '2':
            values['accumulation_json'] = json.dumps(dict(status='ready', state='breakout_observed',
                confirmation='live_provisional', asof=AT.isoformat(), history_asof=AT.date().isoformat(),
                window=20, breakout_level=9_990., failure_level=9_900.))
        metrics.append(SimpleNamespace(**values))
    db = Database(settings)
    try:db.persist(SimpleNamespace(stocks=metrics, sectors=[]), source='live')
    finally:db.close()


def test_management_tab_filters_and_exports_only_current_candidates(tmp_path, monkeypatch):
    from app import write_status
    from database import Database
    import management_view
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    settings = replace(Settings(), database_path=tmp_path/'live.db', status_path=tmp_path/'status.json')
    seed(settings)
    write_status(settings.status_path, dict(status(), database_path=str(settings.database_path)))
    monkeypatch.setenv('TSE_STATUS_PATH', str(settings.status_path))
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):return AT
    monkeypatch.setattr(management_view, 'datetime', Clock)
    async def forbidden(*args, **kwargs):raise AssertionError('Dashboard attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send', forbidden)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert not app.exception
    assert app.tabs[0].label == 'داشبورد مدیریتی' and len(app.tabs) == 11
    def strict_table():
        return [item.value for item in app.tabs[0].dataframe if 'خالص ورود حقیقی (تومان)' in item.value.columns][0]
    table = strict_table()
    assert len(table) == 2 and 'خالص ورود حقیقی (تومان)' in table
    assert set(table) == {'رتبه', *COLUMNS.values()}
    assert any(item.proto.label == 'دریافت همین فهرست CSV' for item in app.get('download_button'))
    app.selectbox(key='management_group').set_value('breakout_observed').run(timeout=20)
    assert not app.exception and list(strict_table()['نماد']) == ['نماد2']
    assert any('سطح شکست (ریال)' in item.value.columns for item in app.tabs[0].dataframe)
    app.selectbox(key='management_group').set_value('all').run(timeout=20)
    app.selectbox(key='management_industry').set_value('فلزات').run(timeout=20)
    assert not app.exception and len(strict_table()) == 1
    assert strict_table().iloc[0]['نماد'] == 'نماد1'
    app.selectbox(key='management_industry').set_value('همه صنایع').run(timeout=20)
    db = Database(settings)
    try:
        frozen = db.read_table('buy_signals')
        with db.engine.begin() as conn:
            conn.exec_driver_sql("UPDATE signal_states SET state='invalidated' WHERE inscode='1'")
        assert db.read_table('buy_signals') == frozen
    finally:db.close()
    app.run(timeout=20)
    assert not app.exception and list(strict_table()['نماد']) == ['نماد2']
    # No stale download remains when the market closes or engine becomes inactive.
    write_status(settings.status_path, dict(status(), state='outside_hours', database_path=str(settings.database_path)))
    app.run(timeout=20)
    assert not app.exception
    assert not any('خالص ورود حقیقی (تومان)' in frame.value.columns for frame in app.tabs[0].dataframe)
    stored=[frame.value for frame in app.tabs[0].dataframe if 'همه شروط خرید فعلی' in frame.value.columns][0]
    assert set(stored['همه شروط خرید فعلی'])=={'فقط در نمای زنده'}
    assert not any(item.proto.label == 'دریافت همین فهرست CSV' for item in app.get('download_button'))
