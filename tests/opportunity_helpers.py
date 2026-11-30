from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
import json

from config import Settings
from entry_quality import assess_entry
from test_entry_quality import stock

AT=datetime(2026,11,4,7,tzinfo=timezone.utc)


def metric(at=AT,settings=None,**changes):
    settings=settings or Settings()
    essential=changes.pop('essential',{})
    entry=changes.pop('entry',{})
    daily=changes.pop('daily',{})
    pattern=changes.pop('pattern',{})
    sample=stock()
    sample.daily_context.update(asof=at.date().isoformat(),average_turnover_30d=3_000_000_000.)
    sample.best_ask_volume=80_000
    e=assess_entry(sample,timestamp=at,quality_ok=True,queue_status='clear',turnover_5m=300_000_000.,settings=settings)
    e.update(clock_basis='symbol_source',instrument_verified=True,tradable_verified=True)
    e.update(entry)
    essentials=dict(status='ok',institutional_status='ok',sustained_inflow=True,continuity_status='confirmed',price_return_5m_percent=.4)
    essentials.update(essential)
    d=dict(asof=at.date().isoformat(),price_status='ready',numeric_status='ok',flow_status='unavailable')
    d.update(daily)
    values=dict(timestamp=at,inscode='1',symbol='نمونه',sector_code='27',sector_name='فلزات',
        last_price=10000.,buyer_power=3.,per_capita_buy=30_000_000.,volume_ratio=1.1,
        net_real_inflow=1_000_000_000.,net_real_volume=1_000_000.,smart_score=50.,change_percent=4.,
        inflow_5m=100_000_000.,inflow_10m=200_000_000.,queue_status='clear',eligible=False,
        reason='legacy_filters_not_passed',quality='ok',history_status='ready',history_sessions=30,
        history_last_session=(at-timedelta(days=1)).date().isoformat(),volume_ratio_30d=2.5,
        transfer_risk='unknown',level_one_confirmation='insufficient_data',
        entry_quality_json=json.dumps(e),essential_json=json.dumps(essentials),daily_context_json=json.dumps(d),
        same_time_json='{}',accumulation_json=json.dumps(pattern))
    values.update(changes)
    return SimpleNamespace(**values)


def batch(at=AT,metrics=None,**changes):
    return SimpleNamespace(timestamp=at,stocks=metrics if metrics is not None else [metric(at,**changes)],sectors=[],warming_up=False)


def breakout(at=AT,**changes):
    values=dict(status='ready',asof=at.isoformat(),history_asof=at.date().isoformat(),
        state='breakout_observed',confirmation='live_provisional',breakout_level=9950.,failure_level=9900.,profiles=[])
    values.update(changes);return values
