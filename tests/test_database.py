from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import Database


def settings(path):
    return SimpleNamespace(database_path=path, second_wave_minutes=30,
                           second_wave_growth=0.5, second_wave_min_increment=1e9,
                           retention_days=30)


def batch(when, inflow=5e9, eligible=True):
    stock = SimpleNamespace(timestamp=when, inscode="123", symbol="نمونه",
                            sector_code="01", sector_name="Sample sector",
                            last_price=10000., buyer_power=3., per_capita_buy=60e6,
                            volume_ratio=2., net_real_inflow=inflow, smart_score=88.,
                            net_real_volume=inflow * 10 / 10000.,
                            inflow_5m=1e9, inflow_10m=None, change_percent=1.,
                            queue_status="open", quality="valid", eligible=eligible,
                            reason="All candidate rules passed")
    sector = SimpleNamespace(timestamp=when, sector_code="01", sector_name="Sample sector",
                             total_turnover=10e9, net_real_inflow=inflow,
                             momentum_ratio=0.5, inflow_5m=1e9, inflow_10m=None)
    return SimpleNamespace(stocks=[stock], sectors=[sector])


def test_restart_dedup_second_wave_and_utc(tmp_path):
    config = settings(tmp_path / "local.db")
    now = datetime(2026, 11, 2, 7, tzinfo=timezone.utc)
    db = Database(config)
    first = db.persist(batch(now))
    assert len(first) == 1 and first[0]["wave"] == 1
    assert db.persist(batch(now)) == []
    assert len(db.read_table("stock_metric_logs")) == 1
    db.close()
    db = Database(config)
    assert db.persist(batch(now + timedelta(minutes=29), 9e9)) == []
    assert db.persist(batch(now + timedelta(minutes=30), 7e9)) == []
    second = db.persist(batch(now + timedelta(minutes=31), 7.5e9))
    assert len(second) == 1 and second[0]["wave"] == 2
    assert db.persist(batch(now + timedelta(minutes=90), 20e9)) == []
    persisted = db.read_table("buy_signals")
    assert persisted[0]["timestamp"].tzinfo is not None
    assert persisted[0]["entry_status"] == "candidate"
    assert len(db.pending_alerts()) == 2
    db.set_alert_status(first[0]["id"], "sent")
    assert len(db.pending_alerts()) == 1
    db.close()


def test_tehran_trading_day_is_not_utc_day(tmp_path):
    db = Database(settings(tmp_path / "local.db"))
    before = datetime(2026, 11, 2, 20, 29, tzinfo=timezone.utc)
    after = before + timedelta(minutes=2)
    assert db.persist(batch(before))[0]["trading_day"] == "2026-11-02"
    assert db.persist(batch(after))[0]["trading_day"] == "2026-11-03"
    db.close()


def test_concurrent_persistence_is_atomic(tmp_path):
    config = settings(tmp_path / "local.db")
    databases = [Database(config), Database(config)]
    now = datetime(2026, 11, 2, 7, tzinfo=timezone.utc)
    with ThreadPoolExecutor(2) as pool:
        counts = list(pool.map(lambda db: len(db.persist(batch(now))), databases))
    assert sum(counts) == 1
    assert len(databases[0].read_table("buy_signals")) == 1
    for db in databases:
        db.close()


def test_cleanup_and_invalid_status(tmp_path):
    db = Database(settings(tmp_path / "local.db"))
    now = datetime(2026, 11, 2, 7, tzinfo=timezone.utc)
    signal = db.persist(batch(now))[0]
    db.cleanup(now + timedelta(days=31))
    assert db.read_table("stock_metric_logs") == []
    assert len(db.pending_alerts()) == 1  # Durable pending alerts survive retention.
    db.set_alert_status(signal["id"], "sent")
    db.cleanup(now + timedelta(days=31))
    assert db.read_table("buy_signals") == []
    with pytest.raises(ValueError):
        db.set_alert_status(1, "invalid")
    with pytest.raises(ValueError):
        db.read_table("sqlite_master")
    with pytest.raises(ValueError):
        db.persist(batch(now.replace(tzinfo=None)))
    db.close()


def test_ineligible_never_signals(tmp_path):
    db = Database(settings(tmp_path / "local.db"))
    assert db.persist(batch(datetime.now(timezone.utc), eligible=False)) == []
    assert len(db.read_table("stock_metric_logs")) == 1
    db.close()


def test_real_analyzer_missing_metrics_are_persisted(tmp_path):
    from analyzer import Analyzer
    from config import Settings
    from domain import MarketSnapshot, StockSnapshot

    config = Settings(database_path=tmp_path / "local.db")
    now = datetime.now(timezone.utc)
    stocks = [StockSnapshot(
        inscode="123", symbol="Sample", sector_code="01", sector_name="Sector",
        last_price=10000., previous_close=10000., total_volume=1000., base_volume=100.,
        real_buy_volume=700., real_buy_count=1, real_sell_volume=300., real_sell_count=1,
        instrument_type="stock", trading_status="active",  # Missing turnover is valid.
    ), StockSnapshot(
        inscode="456", symbol="Invalid", sector_code="01", sector_name="Sector",
        last_price=float("nan"), previous_close=10000., total_volume=1000., base_volume=100.,
        real_buy_volume=700., real_buy_count=0, real_sell_volume=300., real_sell_count=1,
    )]
    analysis = Analyzer(config).analyze(MarketSnapshot(now, stocks, now, now))
    db = Database(config)
    assert db.persist(analysis) == []
    rows = {row["inscode"]: row for row in db.read_table("stock_metric_logs")}
    assert rows["456"]["net_real_inflow"] is None
    assert rows["456"]["last_price"] is None
    assert rows["123"]["volume_basis"] == "base_volume"
    assert rows["123"]["score_weights"] == "[25,25,20,20,10]"
    sectors = db.read_table("sector_snapshots")
    assert len(sectors) == 1 and sectors[0]["total_turnover"] is None
    db.close()


def test_second_wave_requires_new_net_volume_not_only_price_revaluation(tmp_path):
    db = Database(settings(tmp_path / "local.db"))
    now = datetime(2026, 11, 2, 7, tzinfo=timezone.utc)
    initial = batch(now, 5e9)
    assert len(db.persist(initial)) == 1
    inflated = batch(now + timedelta(minutes=31), 8e9)
    inflated.stocks[0].last_price = 16000.
    inflated.stocks[0].net_real_volume = initial.stocks[0].net_real_volume + 1000
    assert db.persist(inflated) == []
    confirmed = batch(now + timedelta(minutes=32), 9e9)
    assert len(db.persist(confirmed)) == 1
    assert len(db.read_table("buy_signals")) == 2
    db.close()


def test_second_wave_fails_closed_if_raw_volume_unknown(tmp_path):
    db = Database(settings(tmp_path / "local.db"))
    now = datetime(2026, 11, 2, 7, tzinfo=timezone.utc)
    initial = batch(now)
    initial.stocks[0].net_real_volume = None
    assert len(db.persist(initial)) == 1
    assert db.persist(batch(now + timedelta(minutes=31), 9e9)) == []
    db.close()
