"""Deterministic synthetic market, never a recording of actual TSE trading."""
from datetime import datetime
from domain import MarketSnapshot, StockSnapshot


def demo_snapshot(timestamp: datetime, tick: int) -> MarketSnapshot:
    stocks = []
    for i, (symbol, sector, name) in enumerate([
        ("نمونه‌فلز", "27", "فلزات نمونه"),
        ("نمونه‌بانک", "57", "بانک نمونه"),
        ("نمونه‌شیمی", "44", "شیمیایی نمونه"),
        ("نمونه‌خودرو", "34", "خودرو نمونه"),
    ]):
        buy = 20_000_000 + tick * 200_000 + i * 100_000
        sell = 5_000_000 + tick * 50_000
        volume = buy + 4_000_000
        price = 10_000 + i * 100
        stocks.append(StockSnapshot(
            inscode=f"DEMO{i + 1}", symbol=symbol, sector_code=sector,
            sector_name=name, last_price=price, previous_close=price,
            total_volume=volume, base_volume=1_000_000,
            real_buy_volume=buy, real_buy_count=100,
            real_sell_volume=sell, real_sell_count=200,
            institutional_buy_volume=volume-buy, institutional_sell_volume=volume-sell,
            institutional_buy_count=5,institutional_sell_count=10,
            trade_count=1000+tick*10,shares_outstanding=1_000_000_000,
            turnover_rials=volume * price, upper_limit=price * 1.03,
            best_ask_volume=100_000, best_bid_volume=100_000,
            best_bid_price=price, best_ask_price=price + 1,
            source_timestamp=timestamp.isoformat(),
            day_high_price=price*1.03,day_low_price=price*.97,
            instrument_type="equity", trading_status="active",
        ))
    return MarketSnapshot(timestamp, stocks, timestamp, timestamp, source="demo")
