from dataclasses import replace
import pytest
from config import Settings
from daily_backtest import seed_demo, study
from history import HistoryStore


@pytest.fixture
def daily(tmp_path):
    store = HistoryStore(tmp_path/"daily.sqlite3")
    try:
        seed_demo(store)
        prices, clients, source = store.load("DEMO")
        assert source == ["synthetic_demo"]
        return prices, clients
    finally:
        store.close()


def test_daily_strategy_prior_window_next_session_entry(daily):
    prices, clients = daily
    report = study(prices, clients, Settings())
    assert report["signals"] == report["evaluated"] == 3
    assert "NOT_intraday" in report["study"]
    assert report["trades"][0]["date"] == prices[40].trading_date
    assert report["trades"][0]["entry_date"] == prices[41].trading_date
    assert report["trades"][0]["exit_date"] == prices[45].trading_date
    assert report["trades"][0]["volume_over_prior_sessions"] == 10


def test_daily_costs_reduce_hypothetical_returns(daily):
    a = study(*daily, Settings())
    b = study(*daily, Settings(),buy_cost_bps=30,sell_cost_bps=80,slippage_bps=10)
    assert b["mean_net_return_percent"] < a["mean_net_return_percent"]


def test_corporate_action_gap_skipped_not_fictitious_profit(daily):
    prices, clients = daily
    prices[43] = replace(prices[43], previous_close=prices[42].close_price/2)
    report = study(prices, clients, Settings())
    assert report["skipped_count"] == 1
    assert report["skipped"][0]["reason"] == "corporate_action_or_reference_price_break"


def test_future_data_not_used_to_form_signal(daily):
    prices, clients = daily
    before = study(prices[:41],clients,Settings())
    after = study(prices,clients,Settings())
    assert before["signals"] == 1
    assert before["evaluated"] == 0
    assert before["skipped"][0]["signal_date"] == after["trades"][0]["date"]


def test_missing_client_data_undefined_counts_and_totals(daily):
    prices, clients = daily
    missing = study(prices, [c for c in clients if c.trading_date!=prices[40].trading_date], Settings())
    assert missing["signals"] == 2 and missing["excluded_days"]["missing_client_data"] == 1
    clients[40] = replace(clients[40], real_buy_count=0)
    assert study(prices,clients,Settings())["signals"] == 2
    clients[70] = replace(clients[70], real_buy_volume=prices[70].volume*2)
    assert study(prices,clients,Settings())["signals"] == 1


def test_zero_signals_are_not_reported_as_zero_profit(daily):
    report = study(*daily, replace(Settings(), per_capita_min=1e20))
    assert report["evaluated"] == 0
    assert report["mean_net_return_percent"] is None


def test_volume_baseline_not_compared_across_reference_break(daily):
    prices, clients = daily
    prices[40] = replace(prices[40], previous_close=prices[39].close_price/2)
    report = study(prices,clients,Settings())
    assert report["signals"] == 2
    assert report["excluded_days"]["reference_break_in_lookback"] > 0


@pytest.mark.parametrize("kwargs", [{"holding_sessions":0},{"holding_sessions":1.5},{"buy_cost_bps":float("nan")}, {"lookback":0}])
def test_daily_invalid_parameters(daily,kwargs):
    with pytest.raises(ValueError):
        study(*daily,Settings(),**kwargs)


def test_exit_uses_last_trade_not_non_executable_reference_close(daily):
    prices,clients=daily
    prices[45]=replace(prices[45],last_price=prices[45].close_price*.995)
    report=study(prices,clients,Settings())
    trade=report["trades"][0]
    assert trade["exit_last_rials"]==prices[45].last_price
    assert trade["exit_reference_close_rials"]==prices[45].close_price
    assert trade["gross_return_percent"]==pytest.approx((prices[45].last_price/prices[41].open_price-1)*100)
    assert report["rules"]["exit"]=="Nth_traded_session_last_trade"
