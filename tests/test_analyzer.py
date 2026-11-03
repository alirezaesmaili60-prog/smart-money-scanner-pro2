"""Synthetic fixtures only; these tests never contact a market endpoint."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from analyzer import Analyzer
from config import Settings
from domain import MarketSnapshot, StockSnapshot

START = datetime(2026, 11, 2, 6, 0, tzinfo=timezone.utc)


def equity(**changes):
    values = dict(
        inscode="synthetic-1", symbol="نمونه", sector_code="01", sector_name="Synthetic sector",
        last_price=10_000, previous_close=10_000, total_volume=20_000_000,
        base_volume=5_000_000, real_buy_volume=10_000_000, real_buy_count=100,
        real_sell_volume=5_000_000, real_sell_count=200,
        turnover_rials=200_000_000_000, upper_limit=10_500,
        best_ask_volume=10_000, best_bid_volume=10_000,
        best_bid_price=9_999, best_ask_price=10_000,
        instrument_type="common_stock", trading_status="active",
    )
    values.update(changes)
    return StockSnapshot(**values)


def sample(at=START, stocks=None, **changes):
    values = dict(timestamp=at, stocks=stocks or [equity()], market_received_at=at,
                  clients_received_at=at, source="demo")
    values.update(changes)
    return MarketSnapshot(**values)


def analyze(analyzer, at=START, stocks=None, **changes):
    snapshot = sample(at, stocks, **changes)
    return analyzer.analyze(snapshot, now=at)


def warm(analyzer):
    analyze(analyzer)
    return analyze(analyzer, START + timedelta(minutes=5), [equity(
        real_buy_volume=12_000_000, real_sell_volume=5_500_000,
        total_volume=23_000_000, turnover_rials=230_000_000_000)])


def test_rial_toman_units_and_real_counts():
    result = analyze(Analyzer(Settings()))
    metric = result.stocks[0]
    assert metric.buyer_power == 4
    assert metric.per_capita_buy == 100_000_000
    assert metric.net_real_inflow == 5_000_000_000
    assert metric.net_real_volume == 5_000_000
    assert metric.volume_ratio == 4
    assert metric.volume_basis == "base_volume"
    assert result.sectors[0].total_turnover == 20_000_000_000


def test_warmup_and_positive_five_minute_inflow():
    analyzer = Analyzer(Settings())
    first = analyze(analyzer)
    assert first.warming_up and not first.stocks[0].eligible
    second = analyze(analyzer, START + timedelta(minutes=5), [equity(
        real_buy_volume=12_000_000, real_sell_volume=5_500_000,
        total_volume=23_000_000, turnover_rials=230_000_000_000)])
    metric = second.stocks[0]
    assert metric.inflow_5m == 1_500_000_000
    assert metric.inflow_10m is None
    assert metric.eligible
    assert second.warming_up  # The 10-minute window is still unavailable.
    assert second.sectors[0].momentum_ratio == 0.5


def test_price_change_alone_never_creates_window_inflow():
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(last_price=10_100)])
    metric = result.stocks[0]
    assert metric.net_real_inflow == 5_050_000_000
    assert metric.inflow_5m == 0
    assert not metric.eligible


def test_ten_minute_window_uses_volume_difference():
    analyzer = Analyzer(Settings())
    warm(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=10), [equity(
        last_price=10_100, real_buy_volume=14_000_000, real_sell_volume=6_000_000,
        total_volume=25_000_000, turnover_rials=251_000_000_000)])
    metric = result.stocks[0]
    assert metric.inflow_10m == 3_000_000 * 10_100 / 10
    assert metric.inflow_5m == 1_500_000 * 10_100 / 10
    assert not result.warming_up


@pytest.mark.parametrize("changes", [
    {"real_buy_count": 0}, {"real_sell_count": 0},
    {"real_sell_volume": 0}, {"base_volume": 0},
    {"previous_close": 0}, {"last_price": float("nan")},
    {"total_volume": -1}, {"real_buy_volume": 21_000_000},
    {"real_buy_count": 1.5}, {"real_sell_count": True},
])
def test_missing_or_invalid_denominators_never_signal(changes):
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(**changes)])
    assert not result.stocks[0].eligible
    assert 0 <= result.stocks[0].smart_score <= 100


def test_stale_data_and_source_skew_are_not_appended():
    analyzer = Analyzer(Settings())
    stale = analyzer.analyze(sample(), now=START + timedelta(minutes=2))
    assert "stale_data" in stale.stocks[0].quality
    skew = analyze(analyzer, clients_received_at=START - timedelta(seconds=16))
    assert "source_skew" in skew.stocks[0].quality
    fresh = analyze(analyzer, START + timedelta(minutes=5))
    assert fresh.stocks[0].inflow_5m is None


def test_counter_reset_invalidates_history():
    analyzer = Analyzer(Settings())
    warm(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=6), [equity(
        real_buy_volume=1_000_000, real_sell_volume=100_000, total_volume=2_000_000,
        turnover_rials=20_000_000_000)])
    assert "counter_reset" in result.stocks[0].quality
    assert result.stocks[0].inflow_5m is None
    assert not result.stocks[0].eligible


def test_count_reset_also_invalidates_history():
    analyzer = Analyzer(Settings())
    warm(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=6), [equity(
        real_buy_volume=13_000_000, real_sell_volume=6_000_000,
        real_buy_count=50, total_volume=24_000_000,
        turnover_rials=240_000_000_000)])
    assert "counter_reset" in result.stocks[0].quality
    assert result.stocks[0].inflow_5m is None


def test_tehran_midnight_resets_history_even_same_utc_day():
    analyzer = Analyzer(Settings())
    before = datetime(2026, 11, 2, 20, 29, tzinfo=timezone.utc)
    analyze(analyzer, before)
    result = analyze(analyzer, before + timedelta(minutes=5))
    assert result.stocks[0].inflow_5m is None
    assert result.warming_up


def test_gaps_do_not_masquerade_as_five_minute_windows():
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=8))
    assert result.stocks[0].inflow_5m is None


def test_repeated_timestamp_and_backward_time_never_signal():
    analyzer = Analyzer(Settings())
    warm(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=5))
    assert "out_of_order" in result.stocks[0].quality
    assert not result.stocks[0].eligible


def test_queue_uses_actual_upper_limit_not_three_percent():
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(
        last_price=10_200, upper_limit=10_200, best_bid_price=10_200, best_ask_volume=0,
        real_buy_volume=12_000_000, total_volume=23_000_000)])
    assert result.stocks[0].queue_status == "locked"
    assert not result.stocks[0].eligible


def test_missing_orderbook_is_unknown_and_fails_strict_mode():
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(
        upper_limit=None, real_buy_volume=12_000_000, total_volume=23_000_000)])
    assert result.stocks[0].queue_status == "unknown"
    assert not result.stocks[0].eligible
    assert "buy_queue_unknown" in result.stocks[0].reason


def test_unverified_or_non_equity_and_halted_symbols_excluded():
    analyzer = Analyzer(Settings())
    result = analyze(analyzer, stocks=[equity(instrument_type="fund"),
        equity(inscode="synthetic-2", trading_status="halted"),
        equity(inscode="synthetic-3", instrument_type=None)])
    assert len(result.sectors) == 1  # Halted equity remains in observed cash totals.
    assert result.sectors[0].net_real_inflow == 5_000_000_000
    assert result.sectors[0].quality == "partial"  # Unknown instrument excluded.
    assert all(not metric.eligible for metric in result.stocks)


def test_queue_locked_even_if_latest_trade_is_below_ceiling():
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(
        best_bid_price=10_500, best_ask_volume=0,
        real_buy_volume=12_000_000, total_volume=23_000_000)])
    assert result.stocks[0].queue_status == "locked"
    assert not result.stocks[0].eligible


def test_ask_above_current_upper_limit_is_not_an_executable_exit_from_buy_queue():
    analyzer=Analyzer(Settings())
    analyze(analyzer)
    result=analyze(analyzer,START+timedelta(minutes=5),[equity(best_bid_price=10500,upper_limit=10500,
                   best_ask_price=10600,best_ask_volume=10000,real_buy_volume=12000000,total_volume=23000000)])
    assert result.stocks[0].queue_status=="locked"
    assert not result.stocks[0].eligible


def test_missing_positive_ask_price_or_out_of_bounds_bid_is_unknown():
    assert Analyzer._queue(equity(best_ask_price=None))=="unknown"
    assert Analyzer._queue(equity(best_bid_price=10600,upper_limit=10500))=="unknown"


def test_missing_actual_turnover_not_silently_approximated():
    analyzer = Analyzer(Settings())
    analyze(analyzer, stocks=[equity(turnover_rials=None)])
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(
        turnover_rials=None, total_volume=23_000_000, real_buy_volume=12_000_000)])
    assert result.sectors[0].total_turnover is None
    assert result.sectors[0].momentum_ratio is None


def test_score_is_transparent_bounded_heuristic():
    result = analyze(Analyzer(Settings()))
    # 25 power +25 per capita +20 base-volume ratio +5 daily +0 short-term +10 sector.
    assert result.stocks[0].smart_score == 85
    assert result.stocks[0].scoring_version == "heuristic-v1"


def test_score_weights_are_configurable():
    result = analyze(Analyzer(Settings(score_weights=(0, 0, 0, 100, 0))))
    assert result.stocks[0].smart_score == 25


@pytest.mark.parametrize("last_price", [9_800, 10_300])
def test_entry_price_bounds_are_inclusive(last_price):
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(
        last_price=last_price, real_buy_volume=12_000_000, total_volume=23_000_000)])
    assert result.stocks[0].eligible


def test_thresholds_are_inclusive():
    analyzer = Analyzer(Settings())
    analyze(analyzer, stocks=[equity(real_buy_volume=9_000_000,
        real_sell_volume=4_800_000, real_buy_count=200, real_sell_count=200,
        total_volume=17_000_000, base_volume=10_000_000)])
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(
        real_buy_volume=10_000_000, real_sell_volume=5_000_000,
        real_buy_count=200, real_sell_count=200, total_volume=18_000_000,
        base_volume=10_000_000)])
    metric = result.stocks[0]
    assert metric.buyer_power == 2
    assert metric.per_capita_buy == 50_000_000
    assert metric.volume_ratio == 1.8
    assert metric.eligible


def test_exceptional_standalone_inflow_can_override_negative_sector():
    analyzer = Analyzer(Settings())
    stable = [equity(inscode=f"other-{i}", sector_code=str(i)) for i in range(3)]
    baseline = equity(inscode="exceptional", sector_code="weak", real_buy_volume=13_000_000,
                      real_sell_volume=4_000_000, total_volume=25_000_000)
    negative_peer = equity(inscode="negative", sector_code="weak", real_buy_volume=1_000_000,
                           real_sell_volume=21_000_000, total_volume=30_000_000)
    analyze(analyzer, stocks=stable + [baseline, negative_peer])
    current = replace(baseline, real_buy_volume=15_000_000, real_sell_volume=5_000_000,
                      total_volume=28_000_000)
    result = analyze(analyzer, START + timedelta(minutes=5), stable + [current, negative_peer])
    candidate = next(stock for stock in result.stocks if stock.inscode == "exceptional")
    assert result.sectors[-1].sector_code == "weak"
    assert result.sectors[-1].net_real_inflow < 0
    assert candidate.eligible
    assert "exceptional_standalone_inflow" in candidate.reason


def test_partial_sector_never_qualifies_as_a_top_sector():
    analyzer = Analyzer(Settings(exceptional_inflow_min=100_000_000_000))
    analyze(analyzer, stocks=[equity(), equity(inscode="bad", real_buy_volume=-1)])
    result = analyze(analyzer, START + timedelta(minutes=5), [
        equity(real_buy_volume=12_000_000, total_volume=23_000_000),
        equity(inscode="bad", real_buy_volume=-1),
    ])
    assert result.sectors[0].quality == "partial"
    assert not next(stock for stock in result.stocks if stock.inscode == "synthetic-1").eligible


def test_duplicate_inscode_and_naive_time_rejected():
    analyzer = Analyzer(Settings())
    with pytest.raises(ValueError, match="Duplicate inscode"):
        analyze(analyzer, stocks=[equity(), equity()])
    with pytest.raises(ValueError, match="timezone-aware"):
        analyzer.analyze(sample(START.replace(tzinfo=None)), now=START)


def test_duplicate_snapshot_does_not_mutate_history():
    analyzer = Analyzer(Settings())
    with pytest.raises(ValueError, match="Duplicate inscode"):
        analyze(analyzer, stocks=[equity(), equity()])
    result = analyze(analyzer)
    assert result.stocks[0].quality == "ok"


def test_rejected_future_day_does_not_poison_current_history():
    analyzer = Analyzer(Settings())
    analyze(analyzer)
    future = sample(START + timedelta(days=1))
    rejected = analyzer.analyze(future, now=START)
    assert "future_timestamp" in rejected.stocks[0].quality
    result = analyze(analyzer, START + timedelta(minutes=5), [equity(
        real_buy_volume=12_000_000, total_volume=23_000_000)])
    assert result.stocks[0].inflow_5m == 2_000_000_000
    assert result.stocks[0].eligible
