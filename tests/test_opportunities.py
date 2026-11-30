from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json

import pytest

from config import Settings
from opportunities import assess_batch
from opportunity_helpers import AT,metric,batch,breakout


def assess(m=None,now=AT,source='live',settings=None):
    return assess_batch(batch(AT,metrics=[m or metric()]),settings or Settings(),source=source,now=now)


def route(result,name='flow'):return next(row for row in result['rows'] if row['route']==name)


def test_detection_and_entry_do_not_require_legacy_score_samehour_or_nominal_order_capacity():
    original=metric();before=deepcopy(vars(original))
    out=assess(original);flow=route(out)
    assert flow['stage']=='entry' and flow['detection_confirmed']
    assert flow['execution_status']=='resize' and flow['capacity_tomans']==30_000_000
    assert flow['reference_order_tomans']==100_000_000
    assert set(flow['missing_optional'])=={'same_time','multiday','transfer'}
    assert not original.eligible and original.level_one_confirmation=='insufficient_data'
    assert vars(original)==before
    assert out['counts']['flow.entry']==1 and out['counts']['verified_tradable']==1
    small=replace(Settings(),entry_order_tomans=10_000_000)
    alternative=route(assess(metric(settings=small),settings=small))
    assert alternative['stage']==flow['stage'] and alternative['detection_confirmed']
    assert alternative['execution_status']=='ready'


def test_missing_optional_data_never_gets_credit_and_missing_relative_history_remains_watch():
    out=route(assess(metric(history_status='unavailable',volume_ratio_30d=None)))
    assert out['stage']=='watch' and not out['detection_confirmed']
    assert 'relative_activity_history_missing' in out['reasons']
    assert out['optional_coverage']['same_time'] is False
    assert out.get('score') is None


@pytest.mark.parametrize('changes',[
    {'quality':'not_verified_tradable'}, {'quality':'instrument_unverified'},
    {'quality':'invalid_values'}, {'quality':'stale_data'},
    {'entry':{'asof':None}}, {'entry':{'asof':(AT-timedelta(seconds=91)).isoformat()}},
    {'entry':{'asof':(AT+timedelta(seconds=16)).isoformat()}},
    {'entry':{'reasons':['outside_trading_session']}},
    {'entry':{'clock_basis':'snapshot_fallback','reasons':['symbol_clock_unavailable']}},
    {'entry':{'instrument_verified':False}}, {'entry':{'tradable_verified':False}},
    {'essential':{'status':'invalid'}},
])
def test_no_actionable_entry_from_unverified_stale_or_invalid_data(changes):
    row=route(assess(metric(**changes)))
    assert row['stage']!='entry' and not row['detection_confirmed']


@pytest.mark.parametrize('changes',[
    {'essential':{'sustained_inflow':False}},
    {'essential':{'continuity_status':'gap'}},
    {'essential':{'price_return_5m_percent':-.1}},
    {'buyer_power':1.9},{'volume_ratio_30d':1.7},{'inflow_5m':None},
    {'transfer_risk':'high'},{'transfer_risk':'caution'},
])
def test_observed_missing_or_failed_detection_conditions_cannot_become_entry(changes):
    row=route(assess(metric(**changes)))
    assert not row['detection_confirmed'] and row['stage']!='entry'


def test_flow_confirmation_survives_unknown_execution_but_does_not_issue_entry():
    row=route(assess(metric(entry={'best_ask_value_tomans':None})))
    assert row['detection_confirmed'] and row['stage']=='watch'
    assert row['capacity_tomans'] is None and row['execution_status']=='insufficient_data'
    assert row['invalidation_level'] is None


def test_negative_flow_and_locked_queue_are_observations_not_unknown_data():
    negative=route(assess(metric(inflow_5m=-10)))
    assert negative['stage']=='invalidated' and 'observed_selling_pressure' in negative['reasons']
    locked=route(assess(metric(queue_status='locked')))
    assert locked['stage']=='invalidated' and locked['immediate_invalidation']
    assert not locked['detection_confirmed']
    stale=route(assess(metric(inflow_5m=-10,entry={'asof':(AT-timedelta(seconds=91)).isoformat()})))
    assert stale['stage']=='insufficient_data' and 'observed_selling_pressure' not in stale['reasons']


@pytest.mark.parametrize('state,basis',[
    ('breakout_observed','live_provisional'),('breakout_confirmed','completed_daily_close_and_last')])
def test_independent_breakout_route_with_distinct_provisional_or_daily_basis(state,basis):
    row=route(assess(metric(pattern=breakout(state=state,confirmation=basis),
        history_status='unavailable',volume_ratio_30d=None)), 'breakout')
    assert row['stage']=='entry' and row['entry_basis']==basis
    assert row['trigger_price']==9950 and row['invalidation_level']==9900
    assert row['entry_min']==9950 and row['entry_max']>9950
    assert not metric().eligible  # Old +3%/per-capita/base-volume gates are independent.


@pytest.mark.parametrize('changes',[
    {'scope':'historical_only_no_live_entry'}, {'status':'invalid'},
    {'asof':(AT-timedelta(seconds=91)).isoformat()},
    {'history_asof':'2026-11-03'}, {'confirmation':'historical_analysis_only'},
])
def test_historical_or_invalid_pattern_cannot_become_live_entry(changes):
    row=route(assess(metric(pattern=breakout(**changes))),'breakout')
    assert row['stage']!='entry' and not row['detection_confirmed']


def test_retest_watch_only_and_fixed_failure_can_invalidate_independently():
    watch=route(assess(metric(pattern=breakout(state='breakout_retest',confirmation='completed_daily_close_and_last'))),'breakout')
    assert watch['stage']=='watch' and watch['interesting']
    failed=route(assess(metric(pattern=breakout(state='breakout_failed'))),'breakout')
    assert failed['stage']=='invalidated' and failed['immediate_invalidation']


def test_no_future_or_base_volume_proxy_can_establish_relative_activity():
    row=route(assess(metric(history_last_session=AT.date().isoformat(),volume_ratio=1000)))
    assert not row['detection_confirmed']
    row=route(assess(metric(history_status='unavailable',daily={'relative_volume_30d':100,'asof':'2026-11-05'})))
    assert not row['detection_confirmed']


def test_json_finite_missing_invalid_sources_and_closed_market():
    result=assess(metric(last_price=float('nan'),quality='invalid_values'))
    json.dumps(result,allow_nan=False)
    assert route(result)['last_price'] is None
    assert route(assess(now=AT+timedelta(hours=3)))['stage']!='entry'
    with pytest.raises(ValueError):assess(source='unknown')
    with pytest.raises(ValueError):assess(now=AT.replace(tzinfo=None))


def test_exact_close_and_invalid_price_cannot_be_actionable_even_if_other_tags_look_valid():
    closed=AT.replace(hour=9,minute=0)  # 12:30 Tehran.
    result=assess_batch(batch(closed),Settings(),source='live',now=closed)
    assert all(row['stage']!='entry' and not row['detection_confirmed'] for row in result['rows'])
    assert not route(assess(metric(last_price=float('nan'))))['detection_confirmed']
