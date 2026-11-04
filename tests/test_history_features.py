"""Synthetic-only tests: no current/future data, silent missing-day skips or fake flows."""
import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json

from config import Settings
from demo import demo_snapshot
from history_features import daily_features, with_live_ratios
from volume_history import VolumeHistory, baseline

DAY = date(2026, 11, 3)
AT = datetime(2026, 11, 3, 7, tzinfo=timezone.utc)


def payloads(count=65):
    prices, clients = [], []
    for i in range(count):
        day = DAY-timedelta(days=i)
        raw = int(day.strftime('%Y%m%d'))
        prices.append(dict(insCode='1', dEven=raw, priceFirst=100, priceMax=110, priceMin=90,
                           pClosing=100, pDrCotVal=100, priceYesterday=100,
                           qTotTran5J=999999 if i == 0 else 100, qTotCap=10000, zTotTran=10))
        clients.append(dict(insCode='1', dEven=raw, buy_I_Volume=80, sell_I_Volume=20,
                            buy_I_Count=8, sell_I_Count=20, buy_N_Volume=20, sell_N_Volume=80,
                            buy_N_Count=2, sell_N_Count=8))
    return {'closingPriceDaily': prices}, {'clientType': clients}


def stock():
    return replace(demo_snapshot(AT, 21).stocks[0], inscode='1', total_volume=200, turnover_rials=20000, trade_count=None)


def test_daily_windows_exclude_today_and_future_and_are_cash_estimates():
    prices, clients = payloads()
    prices['closingPriceDaily'].append(dict(prices['closingPriceDaily'][0], dEven=20261104, qTotTran5J=1e12))
    clients['clientType'].append(dict(clients['clientType'][0], dEven=20261104, buy_I_Volume=1e12))
    result = daily_features(prices, clients, '1', DAY)
    assert result['last_session'] == '2026-11-02'
    assert result['status'] == 'ready'
    assert result['matched_sessions'] == 64
    for n in (3, 5, 10, 20):
        assert result[f'net_real_inflow_{n}d'] == 600*n
        assert result[f'net_institutional_inflow_{n}d'] == -600*n
    assert result['positive_real_days_10'] == 10
    assert result['buyer_power_above_2_days_10'] == 10
    assert result['buyer_power_5d_change'] == 0
    assert result['per_capita_buy_5d_change_percent'] == 0
    assert result['multiday_confirmation'] == 'supported'
    for n in (5, 20, 30, 60):
        assert result[f'average_volume_{n}d'] == 100
    enriched = with_live_ratios(result, stock())
    assert enriched['relative_volume_5d'] == 2
    assert enriched['relative_turnover_30d'] == 2
    assert enriched['relative_trade_count_30d'] is None


def test_missing_middle_client_day_does_not_pull_an_older_day_into_window():
    prices, clients = payloads()
    clients['clientType'].pop(2)
    result = daily_features(prices, clients, '1', DAY)
    assert result['net_real_inflow_3d'] is None
    assert result['net_real_inflow_20d'] is None
    assert result['positive_real_days_10'] is None
    assert result['window_status']['flow_3'] == 'missing_or_invalid_clients'
    assert result['average_volume_30d'] == 100
    assert result['multiday_confirmation'] == 'unavailable'


def test_invalid_client_partition_and_undefined_power_never_become_reassuring():
    prices, clients = payloads()
    clients['clientType'][1]['buy_N_Volume'] = 500
    result = daily_features(prices, clients, '1', DAY)
    assert result['net_real_inflow_3d'] is None
    assert result['consecutive_institutional_buy_days'] is None
    prices, clients = payloads()
    for c in clients['clientType']:
        c['sell_I_Volume'] = 0
        c['sell_I_Count'] = 0
        c['sell_N_Volume'] = 100
    result = daily_features(prices, clients, '1', DAY)
    assert result['buyer_power_above_2_days_10'] is None
    assert result['buyer_power_5d_change'] is None
    assert result['net_real_inflow_3d'] == 2400


def test_corporate_reference_break_disables_cross_break_comparisons():
    prices, clients = payloads()
    prices['closingPriceDaily'][2]['priceYesterday'] = 200
    result = daily_features(prices, clients, '1', DAY)
    assert result['net_real_inflow_3d'] is None
    assert result['average_volume_30d'] is None
    assert result['price_change_5d_percent'] is None
    assert result['window_status']['flow_3'] == 'reference_break'
    assert baseline(prices, '1', DAY)['history_status'] == 'reference_break'


def test_incomplete_and_stale_histories_leave_values_unknown():
    prices, clients = payloads(4)
    result = daily_features(prices, clients, '1', DAY)
    assert result['net_real_inflow_3d'] == 1800
    assert result['net_real_inflow_5d'] is None
    assert result['average_volume_5d'] is None
    assert result['multiday_confirmation'] == 'unavailable'
    result = daily_features(prices, clients, '1', DAY+timedelta(days=30))
    assert result['flow_status'] == 'stale'
    assert result['net_real_inflow_3d'] is None
    assert result['average_volume_5d'] is None


def test_consecutive_institutional_buy_run_uses_completed_adjacent_sessions():
    prices, clients = payloads()
    for c in clients['clientType'][1:4]:
        c.update(buy_I_Volume=20, sell_I_Volume=80, buy_N_Volume=80, sell_N_Volume=20)
    result = daily_features(prices, clients, '1', DAY)
    assert result['consecutive_institutional_buy_days'] == 3
    assert result['positive_institutional_days_10'] == 3
    assert result['multiday_confirmation'] == 'mixed'


class Client:
    def __init__(self, fail_clients=False):
        self.calls = []
        self.closed = False
        self.fail_clients = fail_clients
    async def get(self, route):
        self.calls.append(route)
        prices, clients = payloads()
        if route.startswith('ClosingPrice/'):
            return prices
        if self.fail_clients:
            raise ValueError('synthetic clients unavailable')
        assert route == 'ClientType/GetClientTypeHistory/1'
        return clients
    async def close(self):
        self.closed = True


async def no_sleep(seconds):
    pass


def test_background_combined_cache_and_restart_without_fetch(tmp_path):
    async def scenario():
        settings = replace(Settings(), database_path=tmp_path/'test.db')
        snap = replace(demo_snapshot(AT, 21), stocks=[stock()])
        client = Client()
        service = VolumeHistory(settings, client=client, sleep=no_sleep)
        service.start()
        try:
            service.apply(snap)
            await asyncio.wait_for(service.queue.join(), timeout=1)
            result = service.apply(snap).stocks[0]
            assert result.daily_context['net_real_inflow_20d'] == 12000
            assert result.daily_context['relative_volume_30d'] == 2
            assert len(client.calls) == 2
        finally:
            await service.close()
        restarted = VolumeHistory(settings, client=Client())
        try:
            result = restarted.apply(snap).stocks[0]
            assert result.daily_context['net_real_inflow_3d'] == 1800
            assert restarted.queue.empty() and not restarted.client.calls
        finally:
            await restarted.close()
    asyncio.run(scenario())


def test_price_only_old_cache_is_kept_and_upgraded_not_treated_as_complete(tmp_path):
    async def scenario():
        settings = replace(Settings(), database_path=tmp_path/'test.db')
        client = Client()
        service = VolumeHistory(settings, client=client, sleep=no_sleep)
        path = service._path('1', DAY)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(inscode='1', asof=DAY.isoformat(), payload=payloads()[0])))
        snap = replace(demo_snapshot(AT, 21), stocks=[stock()])
        service.start()
        try:
            pending = service.apply(snap).stocks[0]
            assert pending.average_volume_30d == 100
            assert pending.daily_context['flow_status'] == 'unavailable'
            await asyncio.wait_for(service.queue.join(), timeout=1)
            assert client.calls == ['ClientType/GetClientTypeHistory/1']
            assert service.apply(snap).stocks[0].daily_context['flow_status'] == 'ready'
        finally:
            await service.close()
    asyncio.run(scenario())


def test_client_failure_preserves_volume_but_never_fabricates_zero_flows(tmp_path):
    async def scenario():
        service = VolumeHistory(replace(Settings(), database_path=tmp_path/'test.db'), client=Client(True), sleep=no_sleep)
        snap = replace(demo_snapshot(AT, 21), stocks=[stock()])
        service.start()
        try:
            service.apply(snap)
            await asyncio.wait_for(service.queue.join(), timeout=1)
            current = service.apply(snap).stocks[0]
            assert current.average_volume_30d == 100
            assert current.daily_context['net_real_inflow_3d'] is None
            assert current.daily_context['client_status'] == 'unavailable'
            assert service.queue.empty()
            assert ('1', DAY) in service.retry_at
        finally:
            await service.close()
    asyncio.run(scenario())


def test_overflowing_money_is_unknown_and_never_json_infinity_or_supported():
    prices, clients = payloads()
    for p in prices['closingPriceDaily']:
        p.update(priceFirst=1e308, priceMax=1e308, priceMin=1e308,
                 pClosing=1e308, pDrCotVal=1e308, priceYesterday=1e308)
    result = daily_features(prices, clients, '1', DAY)
    assert result['net_real_inflow_3d'] is None
    assert result['status'] == 'invalid'
    assert result['flow_status'] == 'invalid'
    assert result['multiday_confirmation'] == 'unavailable'
    assert result['window_status']['flow_3'] == 'invalid'
    json.dumps(result, allow_nan=False)


def test_mean_with_large_finite_volume_avoids_intermediate_sum_overflow():
    prices, _ = payloads()
    for p in prices['closingPriceDaily']:
        p['qTotTran5J'] = 1e308
    result = daily_features(prices, None, '1', DAY)
    assert result['average_volume_30d'] is not None
    assert result['average_volume_30d'] <= 1.000000000000001e308
    json.dumps(result, allow_nan=False)


def test_live_ratio_overflow_is_explicitly_invalid_and_json_safe():
    prices, clients = payloads()
    context = daily_features(prices, clients, '1', DAY)
    context['average_volume_5d'] = 1e-308
    sample = replace(stock(), total_volume=1e308)
    result = with_live_ratios(context, sample)
    assert result['relative_volume_5d'] is None
    assert result['numeric_status'] == 'invalid'
    assert result['multiday_confirmation'] == 'unavailable'
    assert context['numeric_status'] == 'finite'  # caller's cache is not mutated
    json.dumps(result, allow_nan=False)


def test_float_underflow_in_power_denominator_does_not_confirm_power():
    prices, clients = payloads()
    for c in clients['clientType']:
        c.update(sell_I_Volume=1e-308, sell_I_Count=10**308, sell_N_Volume=100)
    result = daily_features(prices, clients, '1', DAY)
    assert result['buyer_power_above_2_days_10'] is None
    assert result['numeric_status'] == 'invalid'
    assert result['multiday_confirmation'] == 'unavailable'
    json.dumps(result, allow_nan=False)


def test_trailing_streak_stops_at_reference_break_and_missing_middle_day():
    prices, clients = payloads()
    for c in clients['clientType']:
        c.update(buy_I_Volume=20, sell_I_Volume=80, buy_N_Volume=80, sell_N_Volume=20)
    prices['closingPriceDaily'][3]['priceYesterday'] = 200
    result = daily_features(prices, clients, '1', DAY)
    # Latest three observed sessions are after the reference break into day index3.
    assert result['consecutive_institutional_buy_days'] == 3
    clients['clientType'].pop(2)
    result = daily_features(prices, clients, '1', DAY)
    assert result['consecutive_institutional_buy_days'] == 1
