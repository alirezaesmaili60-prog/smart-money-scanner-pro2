"""Synthetic deterministic fixtures only; no endpoint or local database access."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json

import pytest

from level_one import LevelOne

AT = datetime(2026, 11, 3, 6, tzinfo=timezone.utc)
SETTINGS = SimpleNamespace(confirmation_cycles=3, continuity_max_gap_seconds=75, window_tolerance_seconds=75)


def stock(**changes):
    values = dict(inscode='1', last_price=100, previous_close=100, total_volume=1000,
                  real_buy_volume=700, real_sell_volume=400, real_buy_count=10, real_sell_count=20,
                  institutional_buy_volume=300, institutional_sell_volume=600,
                  institutional_buy_count=2, institutional_sell_count=3,
                  turnover_rials=100000, trade_count=50)
    values.update(changes)
    return SimpleNamespace(**values)


def progressed(tick, **changes):
    values = dict(total_volume=1000+100*tick, real_buy_volume=700+80*tick,
                  real_sell_volume=400+30*tick, institutional_buy_volume=300+20*tick,
                  institutional_sell_volume=600+70*tick, turnover_rials=100000+10000*tick)
    values.update(changes)
    return stock(**values)


def test_essential_metrics_use_raw_institutional_fields_and_toman_units():
    out = LevelOne(SETTINGS).analyze(stock(), AT)
    assert out['status'] == 'ok' and out['institutional_status'] == 'ok'
    assert out['real_net_inflow'] == 3000
    assert out['institutional_net_inflow'] == -3000
    assert out['per_capita_sell'] == 200
    assert out['per_capita_buy'] == 700
    assert out['buyer_power'] == 3.5
    assert out['buyer_seller_count_ratio'] == .5
    assert out['real_buy_share'] == .7 and out['institutional_buy_share'] == .3
    assert out['inflow_turnover_ratio'] == .3
    assert out['average_trade_volume'] == 20 and out['average_trade_value'] == 200
    json.dumps(out, allow_nan=False)


def test_missing_institutional_is_unknown_never_inferred():
    sample = stock()
    for name in ('institutional_buy_volume', 'institutional_sell_volume',
                 'institutional_buy_count', 'institutional_sell_count'):
        delattr(sample, name)
    out = LevelOne(SETTINGS).analyze(sample, AT)
    assert out['status'] == 'partial'
    assert out['institutional_status'] == 'unavailable'
    assert out['institutional_net_inflow'] is None and out['institutional_buy_share'] is None
    assert out['real_net_inflow'] == 3000


def test_inconsistent_institutional_partition_and_zero_denominators_stay_safe():
    analyzer = LevelOne(SETTINGS)
    out = analyzer.analyze(stock(institutional_buy_volume=999), AT)
    assert out['status'] == 'invalid' and out['sustained_inflow'] is None
    out = analyzer.analyze(stock(real_buy_volume=0, real_sell_volume=0,
                                 real_buy_count=0, real_sell_count=0, total_volume=0,
                                 institutional_buy_volume=0, institutional_sell_volume=0,
                                 institutional_buy_count=0, institutional_sell_count=0,
                                 turnover_rials=0, trade_count=0), AT)
    assert out['status'] == 'ok'
    for name in ('buyer_power', 'per_capita_sell', 'buyer_seller_count_ratio',
                 'real_buy_share', 'institutional_buy_share', 'inflow_turnover_ratio'):
        assert out[name] is None
    json.dumps(out, allow_nan=False)


def test_confirmation_requires_three_observed_positive_intervals():
    analyzer = LevelOne(SETTINGS)
    for tick in range(4):
        out = analyzer.analyze(progressed(tick), AT + timedelta(seconds=30*tick))
        assert out['positive_inflow_cycles'] == tick
        assert bool(out['sustained_inflow']) is (tick >= 3)
    assert out['continuity_status'] == 'confirmed' and out['sustained_inflow_seconds'] == 90
    assert out['positive_institutional_cycles'] == 0


def test_price_only_revaluation_does_not_create_inflow_or_continuity():
    analyzer = LevelOne(SETTINGS)
    analyzer.analyze(stock(), AT)
    out = analyzer.analyze(stock(last_price=200), AT + timedelta(minutes=5))
    assert out['real_net_inflow'] == 6000
    assert out['inflow_5m'] == 0 and out['institutional_inflow_5m'] == 0
    assert out['buyer_power_change_5m'] == 0 and out['price_return_5m_percent'] == 100
    assert out['positive_inflow_cycles'] == 0 and out['continuity_status'] == 'gap'


def test_zero_interval_gap_and_invalid_source_break_continuity():
    analyzer = LevelOne(SETTINGS)
    for tick in range(3):
        analyzer.analyze(progressed(tick), AT + timedelta(seconds=30*tick))
    out = analyzer.analyze(progressed(2), AT + timedelta(seconds=90))
    assert out['positive_inflow_cycles'] == 0
    assert out['sustained_inflow'] is False
    out = analyzer.analyze(progressed(3), AT + timedelta(seconds=200))
    assert out['continuity_status'] == 'gap'
    assert out['sustained_inflow'] is None
    analyzer.analyze(progressed(4), AT + timedelta(seconds=230))
    out = analyzer.analyze(progressed(5), AT + timedelta(seconds=240), valid=False)
    assert out['sustained_inflow'] is None and out['status'] == 'invalid'
    out = analyzer.analyze(progressed(6), AT + timedelta(seconds=260))
    assert out['positive_inflow_cycles'] == 0 and out['continuity_status'] == 'interrupted'


def test_duplicate_or_older_observation_does_not_advance_state():
    analyzer = LevelOne(SETTINGS)
    analyzer.analyze(progressed(0), AT)
    analyzer.analyze(progressed(1), AT + timedelta(seconds=30))
    for stamp in (AT, AT+timedelta(seconds=30)):
        out = analyzer.analyze(progressed(99), stamp)
        assert out['continuity_status'] == 'out_of_order'
    out = analyzer.analyze(progressed(2), AT + timedelta(seconds=60))
    assert out['positive_inflow_cycles'] == 0
    assert out['continuity_status'] == 'interrupted'
    for tick in range(3, 6):
        out = analyzer.analyze(progressed(tick), AT + timedelta(seconds=30*tick))
        assert out['positive_inflow_cycles'] == tick-2
        assert out['sustained_inflow'] is (tick == 5)


def test_counter_reset_and_new_day_restart_history():
    analyzer = LevelOne(SETTINGS)
    analyzer.analyze(progressed(0), AT)
    analyzer.analyze(progressed(1), AT + timedelta(seconds=30))
    out = analyzer.analyze(progressed(0), AT + timedelta(seconds=60))
    assert out['continuity_status'] == 'counter_reset'
    assert out['inflow_5m'] is None and out['positive_inflow_cycles'] == 0
    out = analyzer.analyze(progressed(0), AT + timedelta(days=1))
    assert out['continuity_status'] == 'warming_up'
    out = analyzer.analyze(progressed(3), AT + timedelta(seconds=90))
    assert out['continuity_status'] == 'out_of_order'
    assert out['errors'] == ['out_of_order_day']


def test_five_minute_change_uses_exactly_prior_valid_point():
    analyzer = LevelOne(SETTINGS)
    analyzer.analyze(progressed(0), AT)
    for tick in range(1, 11):
        out = analyzer.analyze(progressed(tick, last_price=110), AT + timedelta(seconds=30*tick))
    assert out['inflow_5m'] == 5500
    assert out['institutional_inflow_5m'] == -5500
    assert out['buyer_power_change_5m'] == pytest.approx((1500/10)/(700/20)-3.5)
    assert out['price_return_5m_percent'] == pytest.approx(10)


@pytest.mark.parametrize('change', [dict(last_price=float('nan')), dict(real_buy_count=True),
                                    dict(real_sell_count=-1), dict(real_buy_volume=2000)])
def test_malformed_values_never_become_confirmation(change):
    out = LevelOne(SETTINGS).analyze(stock(**change), AT)
    assert out['status'] == 'invalid' and out['sustained_inflow'] is None
    json.dumps(out, allow_nan=False)


def test_naive_time_is_rejected():
    with pytest.raises(ValueError, match='timezone-aware'):
        LevelOne(SETTINGS).analyze(stock(), AT.replace(tzinfo=None))


def test_market_cap_and_float_normalization_require_observed_denominators():
    analyzer = LevelOne(SETTINGS)
    out = analyzer.analyze(stock(shares_outstanding=100000, free_float_shares=20000), AT)
    assert out['market_cap_tomans'] == 1000000
    assert out['inflow_market_cap_ratio'] == .003
    assert out['inflow_free_float_ratio'] == .015
    assert out['turnover_tomans'] == 10000
    assert out['market_cap_status'] == 'ok' and out['free_float_status'] == 'ok'
    out = LevelOne(SETTINGS).analyze(stock(), AT)
    assert out['inflow_market_cap_ratio'] is None and out['inflow_free_float_ratio'] is None
    assert out['free_float_status'] == 'unavailable'
    out = LevelOne(SETTINGS).analyze(stock(shares_outstanding=100, free_float_shares=200), AT)
    assert out['free_float_status'] == 'invalid' and out['inflow_free_float_ratio'] is None


def test_arithmetic_overflow_is_unknown_and_json_safe():
    out = LevelOne(SETTINGS).analyze(stock(last_price=1e308), AT)
    assert out['status'] == 'invalid' and out['sustained_inflow'] is None
    assert 'nonfinite_result' in out['errors']
    json.dumps(out, allow_nan=False)
