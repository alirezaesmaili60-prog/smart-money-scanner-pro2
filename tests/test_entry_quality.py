"""Synthetic entry evidence; all calculations are pure and network-free."""
from datetime import datetime,timezone
from types import SimpleNamespace
import copy
import json

import pytest

from entry_quality import assess_entry

AT=datetime(2026,11,4,7,tzinfo=timezone.utc)
SETTINGS=SimpleNamespace(entry_order_tomans=100_000_000.,entry_spread_max_bps=50.,
    entry_vwap_max_premium_percent=1.5,entry_daily_participation_max=.01,
    entry_window_participation_max=.1)


def stock(**changes):
    values=dict(last_price=10000.,total_volume=10_000_000.,turnover_rials=100_000_000_000.,
                best_bid_price=10000.,best_ask_price=10000.,best_bid_volume=200000.,
                best_ask_volume=200000.,upper_limit=10300.,instrument_type='equity',trading_status='active',
                daily_context=dict(asof='2026-11-04',price_status='ready',numeric_status='ok',
                    average_turnover_30d=20_000_000_000.,window_status={'volume_30':'ready'}))
    values.update(changes)
    return SimpleNamespace(**values)


def assess(sample=None,**changes):
    args=dict(timestamp=AT,quality_ok=True,queue_status='clear',turnover_5m=2_000_000_000.,settings=SETTINGS)
    args.update(changes)
    return assess_entry(sample or stock(),**args)


def test_complete_vwap_spread_liquidity_use_rial_toman_units():
    out=assess()
    assert out['vwap_rials']==10000
    assert out['vwap_deviation_percent']==0
    assert out['spread_rials']==0 and out['spread_bps']==0
    assert out['best_ask_value_tomans']==200_000_000
    assert out['estimated_order_shares']==100000
    assert out['daily_participation_ratio']==.005
    assert out['window_participation_ratio']==.05
    assert out['ask_coverage_ratio']==2
    assert out['entry_score']==100 and out['status']=='ready'
    assert out['coverage_weight']==100 and out['available_points']==100
    json.dumps(out,allow_nan=False)


def test_vwap_uses_real_turnover_not_last_trade_or_reference_price():
    out=assess(stock(last_price=10050,best_ask_price=10050,best_bid_price=10040))
    assert out['vwap_rials']==10000
    assert out['vwap_deviation_percent']==pytest.approx(.5)
    assert out['components']['vwap']['points']==pytest.approx(20)
    assert out['spread_bps']==pytest.approx(10/10045*10000)


def test_equal_distance_above_and_below_vwap_has_same_heuristic_penalty():
    high=assess(stock(last_price=10100))
    low=assess(stock(last_price=9900))
    assert high['components']['vwap']['points']==low['components']['vwap']['points']
    far=assess(stock(last_price=9800))
    assert far['components']['vwap']['points']==0
    assert 'far_from_vwap' in far['reasons']


def test_wide_spread_and_depth_shortfall_reduce_components_without_fill_claim():
    out=assess(stock(best_bid_price=9900,best_ask_price=10000,best_ask_volume=10000))
    assert out['components']['spread']['points']==0
    assert out['components']['ask_depth']['points']==1
    assert 'wide_spread' in out['reasons'] and 'insufficient_top_ask_depth' in out['reasons']
    assert out['entry_score']==61
    assert 'best_level_only_not_fill_guarantee' in out['limitations']


def test_reference_order_not_absolute_turnover_drives_liquidity():
    context=stock().daily_context
    context['average_turnover_30d']=1_000_000_000.
    out=assess(stock(daily_context=context),turnover_5m=100_000_000.)
    assert out['daily_participation_ratio']==.1
    assert out['components']['daily_liquidity']['points']==1.5
    assert out['components']['window_liquidity']['points']==1.5
    assert out['entry_score']==73


def test_partial_coverage_never_rescales_to_full_score():
    out=assess(stock(daily_context=None),turnover_5m=None)
    assert out['status']=='partial' and out['entry_score'] is None
    assert out['coverage_weight']==70 and out['available_points']==70
    assert out['components']['daily_liquidity']['points'] is None


@pytest.mark.parametrize('change',[{'asof':'2026-11-03'}, {'price_status':'stale'},
    {'numeric_status':'invalid'},{'window_status':{'volume_30':'reference_break'}},
    {'average_turnover_30d':0},{'average_turnover_30d':float('nan')}])
def test_stale_incomplete_or_invalid_history_is_unknown_not_liquid(change):
    context=stock().daily_context;context.update(change)
    out=assess(stock(daily_context=context))
    assert out['entry_score'] is None
    assert out['coverage_weight']==85
    assert out['average_turnover_30d'] is None
    json.dumps(out,allow_nan=False)


@pytest.mark.parametrize('queue,status',[('locked','blocked'),('unknown','unavailable')])
def test_queue_guard_cannot_publish_reassuring_score(queue,status):
    out=assess(queue_status=queue)
    assert out['status']==status and out['entry_score'] is None
    assert out['vwap_rials']==10000


def test_invalid_live_data_halted_and_unverified_do_not_score():
    assert assess(quality_ok=False)['status']=='invalid'
    assert assess(stock(trading_status='halted'))['status']=='blocked'
    assert assess(stock(instrument_type=None))['status']=='unavailable'
    assert assess(stock(trading_status=None))['entry_score'] is None


def test_crossed_missing_or_outside_price_band_book_is_never_zero_spread():
    out=assess(stock(best_bid_price=10001,best_ask_price=10000))
    assert out['status']=='invalid' and out['spread_bps'] is None
    assert assess(stock(best_ask_volume=0))['entry_score'] is None
    assert assess(stock(best_ask_price=10400))['status']=='blocked'
    assert assess(stock(upper_limit=None))['status']=='unavailable'


@pytest.mark.parametrize('kwargs',[dict(total_volume=0,turnover_rials=0),dict(turnover_rials=None),
    dict(total_volume=-1),dict(last_price=float('nan')),dict(turnover_rials=float('inf'))])
def test_no_session_trades_or_invalid_values_remain_json_safe(kwargs):
    out=assess(stock(**kwargs))
    assert out['entry_score'] is None and out['vwap_rials'] is None
    json.dumps(out,allow_nan=False)


def test_window_turnover_cannot_exceed_session_turnover():
    out=assess(turnover_5m=20_000_000_000.)
    assert out['status']=='invalid' and out['entry_score'] is None
    assert 'window_turnover_exceeds_session' in out['reasons']


def test_extreme_finite_values_are_unknown_not_infinite():
    out=assess(stock(total_volume=1e-320,turnover_rials=1e308,best_ask_volume=1e308))
    assert out['entry_score'] is None
    json.dumps(out,allow_nan=False)


def test_inputs_are_not_mutated_and_naive_timestamps_rejected():
    sample=stock();before=copy.deepcopy(vars(sample))
    assess(sample)
    assert vars(sample)==before
    with pytest.raises(ValueError):assess(timestamp=datetime(2026,11,4))


@pytest.mark.parametrize('name,value',[('entry_order_tomans',0),('entry_spread_max_bps',float('inf')),
    ('entry_daily_participation_max',2),('entry_window_participation_max',True)])
def test_bad_settings_do_not_create_scores(name,value):
    settings=SimpleNamespace(**{**vars(SETTINGS),name:value})
    with pytest.raises(ValueError):assess(settings=settings)



def test_reference_share_quantity_is_rounded_down_within_nominal_budget():
    params=SimpleNamespace(**{**vars(SETTINGS),'entry_order_tomans':100_000_001.})
    out=assess(settings=params)
    assert out['estimated_order_shares']==100000
    assert out['estimated_order_shares']*stock().best_ask_price/10<=out['reference_order_tomans']
    tiny=SimpleNamespace(**{**vars(SETTINGS),'entry_order_tomans':10.})
    out=assess(settings=tiny)
    assert out['estimated_order_shares']==0 and out['entry_score'] is None
    assert 'reference_order_below_one_share' in out['reasons']



def test_high_numeric_score_does_not_compensate_for_insufficient_ask_capacity():
    out=assess(stock(best_ask_volume=50000))
    assert out['entry_score']==95
    assert out['status']=='caution' and out['limits_passed'] is False
    assert out['ask_coverage_ratio']==.5
    assert 'insufficient_top_ask_depth' in out['reasons']
    assert assess()['status']=='ready' and assess()['limits_passed'] is True
    assert assess(stock(daily_context=None))['limits_passed'] is None
    assert assess(queue_status='locked')['limits_passed'] is None


@pytest.mark.parametrize('sample,kwargs,flag',[
    (stock(last_price=10200),{},'far_from_vwap'),
    (stock(best_bid_price=9900),{},'wide_spread'),
    (stock(daily_context=dict(asof='2026-11-04',price_status='ready',numeric_status='ok',
          average_turnover_30d=1_000_000_000.,window_status={'volume_30':'ready'})),{},'large_relative_to_daily_turnover'),
    (stock(),{'turnover_5m':100_000_000.},'large_relative_to_recent_turnover'),
])
def test_each_reference_limit_violation_remains_explicit(sample,kwargs,flag):
    out=assess(sample,**kwargs)
    assert out['entry_score'] is not None
    assert out['status']=='caution' and out['limits_passed'] is False
    assert flag in out['reasons']
